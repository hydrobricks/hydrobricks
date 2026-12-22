from __future__ import annotations

import warnings
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from hydrobricks._exceptions import ConfigurationError, DataError, DependencyError
from hydrobricks._optional import HAS_PYSHEDS, HAS_SCIPY, pyshedsGrid

if HAS_SCIPY:
    from scipy import ndimage

warnings.filterwarnings("ignore", category=DeprecationWarning, module="pysheds")

if TYPE_CHECKING:
    from hydrobricks.catchment import Catchment


class CatchmentConnectivity:
    """
    Class to handle connectivity of catchments.
    """

    def __init__(self, catchment: Catchment) -> None:
        """
        Initialize the Connectivity class.

        Parameters
        ----------
        catchment
            The catchment object.
        """
        self.catchment: Catchment = catchment

    def calculate(
        self,
        mode: str = "multiple",
        force_connectivity: bool = False,
        precision: int = 3,
    ) -> pd.DataFrame:
        """
        Calculate the connectivity between hydro units using a flow accumulation
        partition. Connectivity between hydro units is forced to stay within the
        catchment.

        Computes how water flows from each hydro unit to downstream units based on
        flow direction and accumulation. Results in a DataFrame with connectivity
        values representing the fraction of flow directed to each downstream unit.

        Parameters
        ----------
        mode
            The mode to calculate the connectivity:
            'single' = keep the highest connectivity only
            'multiple' = keep all connectivity values (multiple connections)
        force_connectivity
            If True, all hydro units are forced to have a connection to another hydro
            unit. When there is no downstream hydro unit, the connectivity is set to
            the neighboring hydro units, proportionally to the length of the common
            border.
            If False, and if a hydro unit contributes mostly to surfaces out of the
            catchment, the connectivity will be nulled.
            Default is False (recommended).
        precision
            The precision of the connectivity values. Default is 3.
            This is used to round the connectivity values to a given number of
            decimal places.

        Returns
        -------
        pd.DataFrame
            DataFrame with an ``id`` column (the hydro unit ids) and a
            ``connectivity`` column (a dict mapping each downstream hydro unit id to
            its share of the outflow). It can be passed to
            :meth:`HydroUnits.set_connectivity`, or saved with ``to_csv``.
        """
        if not HAS_PYSHEDS:
            raise DependencyError(
                "pysheds is required for connectivity calculations.",
                package_name="pysheds",
                operation="CatchmentConnectivity.calculate",
                install_command="pip install pysheds",
            )

        if self.catchment.dem is None:
            raise ConfigurationError(
                "No DEM to calculate the connectivity.",
                reason="Missing required DEM data",
            )

        if self.catchment.map_unit_ids is None:
            raise ConfigurationError(
                "No hydro units to calculate the connectivity.",
                reason="Catchment not discretized",
            )

        # Create a pysheds instance
        dem_path = self.catchment.dem.files[0]
        grid = pyshedsGrid.from_raster(dem_path)
        dem = grid.read_raster(dem_path)

        # Fill pits and depressions in DEM and resolve flats
        pit_filled_dem = grid.fill_pits(dem)
        flooded_dem = grid.fill_depressions(pit_filled_dem)
        inflated_dem = grid.resolve_flats(flooded_dem)

        # Compute flow direction and flow accumulation
        flow_dir = grid.flowdir(inflated_dem, routing="d8", nodata_out=np.int64(0))

        # Check that the hydro units are defined
        if self.catchment.hydro_units.get_hydro_unit_count() == 0:
            raise ConfigurationError(
                "No hydro units defined in the catchment. "
                "Please define the hydro units before calculating the connectivity.",
                reason="Hydro units not defined",
            )

        # Create a dataframe with the hydro units IDs and a column of empty dictionaries
        unit_ids = self.catchment.hydro_units.get("id")
        df = pd.DataFrame(
            {"id": unit_ids, "connectivity": [{} for _ in range(len(unit_ids))]}
        )

        # Flow accumulation within each hydro unit (equivalent to one masked
        # accumulation per unit, computed in a single pass)
        flow_dir = np.asarray(flow_dir.view(np.ndarray), dtype=np.int64)
        flow_acc_tot = _within_unit_flow_accumulation(
            flow_dir, self.catchment.map_unit_ids, df["id"].to_numpy()
        )

        # Compute the connectivity
        self._sum_contributing_flow_acc(df, flow_acc_tot, flow_dir)

        # The connectivity dicts of the units, processed one by one (a plain loop:
        # pandas row-wise apply was much slower than the work itself).
        connectivity = list(df["connectivity"])

        if force_connectivity:
            if not HAS_SCIPY:
                raise DependencyError(
                    "scipy is required for connectivity calculations "
                    "with force_connectivity=True.",
                    package_name="scipy",
                    operation="CatchmentConnectivity.calculate",
                    install_command="pip install scipy",
                )
            # Remove the connectivity to outside the catchment (key 0), and connect
            # the units left without a downstream unit to their neighbours.
            for unit_id, connect in zip(df["id"], connectivity):
                connect.pop(0, None)
                if not connect:
                    self._connect_to_neighbours(unit_id, connect)

        if mode == "multiple":
            connectivity = [
                _normalize_connectivity(connect, precision, force_connectivity)
                for connect in connectivity
            ]
        elif mode == "single":
            connectivity = [
                _keep_highest_connectivity(connect, force_connectivity)
                for connect in connectivity
            ]
        else:
            raise ConfigurationError(
                "Unknown mode for connectivity calculation."
                " Supported modes are 'single' and 'multiple'.",
                item_name="mode",
                item_value=mode,
                reason="Invalid mode value",
            )

        df["connectivity"] = pd.Series(connectivity, index=df.index, dtype=object)

        # Add the connectivity to the hydro units
        self.catchment.hydro_units.add_property(
            "connectivity", df["connectivity"].to_numpy(), "-"
        )

        return df

    def _connect_to_neighbours(self, unit_id: int, connect: dict) -> None:
        """
        Connect a hydro unit without downstream connectivity to its neighbours.

        The connectivity to each neighbouring hydro unit is the number of its
        cells along the border (in the one-cell dilation of the unit).

        Parameters
        ----------
        unit_id
            The hydro unit id.
        connect
            The (empty) connectivity dictionary of the unit, filled in place.
        """
        unit_map = self.catchment.map_unit_ids
        mask_unit = unit_map == unit_id
        dilated_mask = ndimage.binary_dilation(mask_unit, iterations=1)
        neighbor_ids = np.unique(unit_map[dilated_mask])
        neighbor_ids = neighbor_ids[neighbor_ids != 0]
        neighbor_ids = neighbor_ids[neighbor_ids != unit_id]

        # Count # of cells for each neighbor and set this value as the connectivity
        for neighbor_id in neighbor_ids:
            connect[int(neighbor_id)] = np.count_nonzero(
                unit_map[dilated_mask] == neighbor_id
            )

    def _sum_contributing_flow_acc(
        self, df: pd.DataFrame, flow_acc: np.ndarray, flow_dir: np.ndarray
    ) -> None:
        """
        Sum contributing flow accumulation to downstream hydro units.

        Iterates through all cells in the DEM, traces flow direction, and accumulates
        flow from each hydro unit to the downstream hydro unit it flows into.
        Updates the connectivity dictionary in the DataFrame.

        Parameters
        ----------
        df
            DataFrame containing hydro unit IDs and connectivity dictionaries.
        flow_acc
            2D array of flow accumulation values.
        flow_dir
            2D array of flow direction codes (D8 algorithm: 1,2,4,8,16,32,64,128).
        """
        # Map each unit id to its (mutable) connectivity dict for O(1) lookups.
        # The dicts are shared with the DataFrame, so mutating them updates df
        # in place.
        connect_by_id = dict(zip(df["id"].values, df["connectivity"].values))

        unit_map = np.asarray(self.catchment.map_unit_ids)
        n_rows, n_cols = unit_map.shape
        units = unit_map.ravel()
        codes = flow_dir.ravel()

        # Cells of a hydro unit with a flow direction (pits and flats are <= 0)
        cells = np.flatnonzero((units != 0) & (codes > 0))
        known = np.isin(codes[cells], _D8_CODES)
        if not known.all():
            raise DataError(
                "Unknown flow direction.",
                data_type="flow direction",
                reason="Invalid flow direction value",
            )

        # The cell to which each cell flows, skipping flows out of the grid
        direction = np.searchsorted(_D8_CODES, codes[cells])
        rows = cells // n_cols + _D8_ROW_OFFSETS[direction]
        cols = cells % n_cols + _D8_COL_OFFSETS[direction]
        inside = (rows >= 0) & (rows < n_rows) & (cols >= 0) & (cols < n_cols)
        cells = cells[inside]
        next_cells = rows[inside] * n_cols + cols[inside]

        # Keep the cells that flow to another unit (or out of the catchment)
        unit_from = units[cells].astype(np.int64)
        unit_to = units[next_cells].astype(np.int64)
        crossing = unit_from != unit_to
        cells = cells[crossing]
        unit_from = unit_from[crossing]
        unit_to = unit_to[crossing]

        # Sum the flow accumulation per (unit, downstream unit) pair. The pairs
        # are added in order of their first cell (row-major), as the order of
        # the keys decides the ties when normalizing and rounding.
        pairs = np.stack([unit_from, unit_to], axis=1)
        pairs, first, inverse = np.unique(
            pairs, axis=0, return_index=True, return_inverse=True
        )
        sums = np.bincount(
            inverse.ravel(), weights=flow_acc.ravel()[cells], minlength=len(pairs)
        )
        for k in np.argsort(first, kind="stable"):
            connect = connect_by_id[int(pairs[k, 0])]
            unit_id_next = int(pairs[k, 1])
            connect[unit_id_next] = connect.get(unit_id_next, 0) + float(sums[k])


def _normalize_row(connect: dict) -> dict:
    """
    Normalize connectivity values to sum to 1.0 (in place).

    Parameters
    ----------
    connect
        Connectivity dictionary with values to normalize.

    Returns
    -------
    dict
        The normalized connectivity dictionary.
    """
    total_flow = sum(connect.values())
    for k in connect:
        connect[k] /= total_flow

    return connect


def _round_and_normalize_row(connect: dict, precision: int) -> dict:
    """
    Round connectivity values to specified precision while maintaining sum of 1.

    Uses floor and redistribution algorithm to ensure normalized values
    sum to exactly 1.0 after rounding.

    Parameters
    ----------
    connect
        Connectivity dictionary with values to round.
    precision
        Number of decimal places to round to.

    Returns
    -------
    dict
        Rounded and normalized connectivity dictionary.
    """
    total = sum(connect.values())
    scaled = {k: v * (10**precision) for k, v in connect.items()}
    floored = {k: int(v) for k, v in scaled.items()}
    remainder = {k: v - floored[k] for k, v in scaled.items()}

    # Distribute the remaining difference to the largest remainders
    diff = int(round(total * (10**precision))) - sum(floored.values())
    for k in sorted(remainder, key=remainder.get, reverse=True)[:diff]:
        floored[k] += 1

    # Scale back to the original precision
    return {k: floored[k] / (10**precision) for k in floored}


def _normalize_connectivity(
    connect: dict, precision: int, force_connectivity: bool
) -> dict:
    """
    Normalize and filter the connectivity values of a hydro unit.

    Removes connectivity to areas outside the catchment, normalizes values
    to sum to 1.0, filters out values less than 1%, and rounds to specified
    precision.

    Parameters
    ----------
    connect
        Connectivity dictionary of the unit (modified in place).
    precision
        Number of decimal places for rounding.
    force_connectivity
        If False, a unit whose largest outflow leaves the catchment gets no
        connectivity.

    Returns
    -------
    dict
        The normalized connectivity.
    """
    if not connect:
        return connect

    # If the maximum connectivity leaves the catchment, nullify the connectivity
    max_key = max(connect, key=connect.get)
    if max_key == 0 and not force_connectivity:
        return {}

    # Remove the key 0 if it exists
    connect.pop(0, None)

    # Normalize the connectivity within the catchment
    if sum(connect.values()) == 0:
        return connect
    connect = _normalize_row(connect)

    # Remove connectivity if it is less than 0.01 (1% of the total flow)
    connect = {k: v for k, v in connect.items() if v >= 0.01}
    connect = _normalize_row(connect)

    # Round the connectivity values
    return _round_and_normalize_row(connect, precision)


def _keep_highest_connectivity(connect: dict, force_connectivity: bool) -> dict:
    """
    Keep only the highest connectivity value of a hydro unit.

    Parameters
    ----------
    connect
        Connectivity dictionary of the unit.
    force_connectivity
        If False, a unit whose largest outflow leaves the catchment gets no
        connectivity.

    Returns
    -------
    dict
        The connectivity to the main downstream unit only.
    """
    if not connect:
        return connect

    # If the maximum connectivity leaves the catchment, nullify the connectivity
    max_key = max(connect, key=connect.get)
    if max_key == 0 and not force_connectivity:
        return {}

    return {max_key: 1.0}


# D8 flow direction codes (sorted) and the (row, col) offsets they point to
_D8_CODES = np.array([1, 2, 4, 8, 16, 32, 64, 128], dtype=np.int64)
_D8_ROW_OFFSETS = np.array([0, 1, 1, 1, 0, -1, -1, -1], dtype=np.int64)
_D8_COL_OFFSETS = np.array([1, 1, 0, -1, -1, -1, 0, 1], dtype=np.int64)


def _within_unit_flow_accumulation(
    flow_dir: np.ndarray, unit_map: np.ndarray, unit_ids: np.ndarray
) -> np.ndarray:
    """
    Compute the flow accumulation of every hydro unit in a single pass.

    Gives the same values as running the pysheds D8 accumulation once per hydro
    unit, masked to that unit, and keeping the maximum over the units: each cell
    holds the number of upstream cells of its own unit, or, when larger, the
    accumulation another unit pours into it (pysheds keeps the values that flow
    into the masked cells).

    Parameters
    ----------
    flow_dir
        2D array of D8 flow direction codes (pysheds dirmap, 0 for no data).
    unit_map
        2D array of the hydro unit ids (0 outside the units).
    unit_ids
        The ids of the hydro units.

    Returns
    -------
    np.ndarray
        2D array of the flow accumulation.
    """
    n_rows, n_cols = flow_dir.shape
    n_cells = flow_dir.size
    units = np.asarray(unit_map).ravel()
    codes = flow_dir.ravel()
    in_unit = np.isin(units, unit_ids)

    # Each cell counts itself, unless it has no data
    acc = (in_unit & (codes != 0)).astype(np.float64)

    # The cell each cell drains to, following pysheds: cells without a valid
    # direction drain to themselves, as do cells pointing out of the grid
    # (where a cell is on two borders, the last of left, right, top, bottom
    # decides, as in pysheds).
    valid = in_unit & np.isin(codes, _D8_CODES)
    direction = np.searchsorted(_D8_CODES, codes)
    direction[~valid] = 0
    full_offsets = (_D8_ROW_OFFSETS * n_cols + _D8_COL_OFFSETS)[direction]
    offsets = full_offsets.copy()
    cells = np.arange(n_cells, dtype=np.int64)
    col = cells % n_cols
    row_offset = _D8_ROW_OFFSETS[direction]
    col_offset = _D8_COL_OFFSETS[direction]
    borders = [
        (col == 0, col_offset < 0),
        (col == n_cols - 1, col_offset > 0),
        (cells < n_cols, row_offset < 0),
        (cells >= n_cells - n_cols, row_offset > 0),
    ]
    for on_border, outward in borders:
        offsets[on_border] = np.where(outward, 0, full_offsets)[on_border]
    offsets[~valid] = 0
    targets = cells + offsets

    # Flow links within a unit, and links into another unit's cells
    links = np.flatnonzero(valid & (targets != cells))
    same_unit = units[targets[links]] == units[links]
    internal = links[same_unit]
    leaving = links[~same_unit]

    # Accumulate along the internal links, from the cells without inflow
    indegree = np.bincount(targets[internal], minlength=n_cells)
    has_link = np.zeros(n_cells, dtype=bool)
    has_link[internal] = True
    front = internal[indegree[internal] == 0]
    while front.size:
        downstream = targets[front]
        np.add.at(acc, downstream, acc[front])
        np.subtract.at(indegree, downstream, 1)
        downstream = np.unique(downstream)
        front = downstream[(indegree[downstream] == 0) & has_link[downstream]]

    # What the cells of one unit pour into a cell of another unit (or outside)
    if leaving.size:
        received = np.stack([targets[leaving], units[leaving].astype(np.int64)])
        pairs, inverse = np.unique(received, axis=1, return_inverse=True)
        poured = np.bincount(inverse.ravel(), weights=acc[leaving])
        inflow = np.zeros(n_cells)
        np.maximum.at(inflow, pairs[0], poured)
        acc = np.maximum(acc, inflow)

    return acc.reshape(n_rows, n_cols)
