from __future__ import annotations

import warnings
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from hydrobricks._exceptions import ConfigurationError, DataError, DependencyError
from hydrobricks._optional import HAS_PYPROJ, HAS_SHAPELY, gpd
from hydrobricks._units import Unit, convert_unit, get_unit_enum

if TYPE_CHECKING:
    from hydrobricks.catchment import Catchment

if HAS_SHAPELY:
    from shapely.geometry import MultiPolygon


def extract_ice_thickness_and_mask(
    catchment: Catchment, ice_thickness: str | Path
) -> tuple[np.ndarray, np.ndarray]:
    """Extract the ice thickness raster and the corresponding glacier mask.

    Resamples the ice-thickness raster to the DEM resolution, zeroes it outside the
    catchment DEM, and derives a binary glacier presence mask (1 where the ice is
    thicker than 0).

    Parameters
    ----------
    catchment
        The catchment object (with its DEM extracted).
    ice_thickness
        Path to the TIF file containing the glacier thickness in meters.

    Returns
    -------
    A tuple ``(ice_thickness_data, glaciers_mask)`` where ``ice_thickness_data`` is
    the resampled thickness array (m) and ``glaciers_mask`` is a binary mask.
    """
    if not HAS_PYPROJ:
        raise DependencyError(
            "pyproj is required to process glacier ice thickness data.",
            package_name="pyproj",
            operation="glacier_cover.extract_ice_thickness_and_mask",
            install_command="pip install pyproj",
        )

    # Extract the ice thickness and resample it to the DEM resolution
    catchment.extract_attribute_raster(
        ice_thickness,
        "ice_thickness",
        resample_to_dem_resolution=True,
        resampling="average",
    )
    ice_thickness_data = catchment.attributes["ice_thickness"]["data"]
    ice_thickness_data[catchment.dem_data == 0] = 0.0

    glaciers_mask = np.zeros(catchment.dem_data.shape)
    glaciers_mask[ice_thickness_data > 0] = 1

    return ice_thickness_data, glaciers_mask


def extract_glacier_mask_from_shapefile(
    catchment: Catchment, glacier_outline: str | Path
) -> np.ndarray:
    """Extract the glacier cover mask from a glacier outline shapefile.

    Clips the glacier outlines to the catchment extent and rasterizes them onto the
    catchment DEM grid.

    Parameters
    ----------
    catchment
        The catchment object (with its DEM extracted).
    glacier_outline
        Path to the SHP file containing the glacier extents.

    Returns
    -------
    A mask array over the DEM grid, holding the DEM elevation where a glacier is
    present and ``-9999`` elsewhere.
    """
    # Clip the glaciers to the catchment extent
    all_glaciers = gpd.read_file(glacier_outline)
    all_glaciers = all_glaciers.to_crs(catchment.crs)
    if catchment.outline[0].geom_type == "MultiPolygon":
        glaciers = gpd.clip(all_glaciers, catchment.outline[0])
    elif catchment.outline[0].geom_type == "Polygon":
        glaciers = gpd.clip(all_glaciers, MultiPolygon(catchment.outline))
    else:
        raise DataError(
            "The catchment outline must be a (multi)polygon.",
            data_type="catchment outline",
            reason="Invalid geometry type",
        )
    glaciers = _simplify_df_geometries(glaciers)

    # Get the glacier mask
    glaciers_mask = catchment.mask_dem(glaciers, -9999)

    return glaciers_mask


def initialize_glacier_cover_from_extent(
    catchment: Catchment,
    ice_thickness: str | Path | None = None,
    glacier_outline: str | Path | None = None,
    land_cover: str | None = None,
) -> None:
    """Initialize the glacier land cover of a catchment from a glacier extent.

    A lightweight alternative to
    ``GlacierEvolutionDeltaH.compute_initial_ice_thickness`` for when only the
    initial glacier cover is needed (not a delta-h / area-scaling lookup table). It
    extracts the glacier extent from an ice-thickness raster or a glacier-outline
    shapefile, computes the glacier area of each hydro unit, and sets the glacier
    land-cover fractions on the catchment. Unlike ``compute_initial_ice_thickness``
    it does not discretize the glacier into elevation bands nor compute per-band ice
    thicknesses, which are only needed for the glacier-evolution lookup tables.

    Parameters
    ----------
    catchment
        The (already discretized) catchment object.
    ice_thickness
        Path to the TIF file containing the glacier thickness in meters. Either this
        or ``glacier_outline`` must be provided (not both).
    glacier_outline
        Path to the SHP file containing the glacier extents. Either this or
        ``ice_thickness`` must be provided (not both).
    land_cover
        Name of the glacier land cover to initialize. If None (default), the single
        land cover of type 'glacier' is detected from the catchment.
    """
    if glacier_outline is None and ice_thickness is None:
        raise DataError(
            "Either glacier_outline or ice_thickness should be provided.",
            data_type="glacier",
            reason="Missing required parameter",
        )
    if glacier_outline is not None and ice_thickness is not None:
        raise DataError(
            "Either glacier_outline or ice_thickness should be provided, not both.",
            data_type="glacier",
            reason="Conflicting parameters",
        )
    if catchment.map_unit_ids is None:
        raise ConfigurationError(
            "Catchment has not been discretized. "
            "Please run create_elevation_bands() first.",
            reason="Catchment not initialized",
        )

    if ice_thickness is not None:
        _, glaciers_mask = extract_ice_thickness_and_mask(catchment, ice_thickness)
    else:
        glaciers_mask = extract_glacier_mask_from_shapefile(catchment, glacier_outline)

    glacier_df = _glacier_area_per_unit(catchment, glaciers_mask)
    initialize_glacier_cover(catchment, glacier_df, land_cover)


def initialize_glacier_covers_split_by_elevation(
    catchment: Catchment,
    ela: float,
    ice_thickness: str | Path | None = None,
    glacier_outline: str | Path | None = None,
    ice_cover: str = "glacier_ice",
    firn_cover: str = "glacier_firn",
) -> None:
    """Initialize two glacier land covers split at an elevation (the ELA).

    PREVAH-style setups distinguish bare ice (below the equilibrium line
    altitude) from firn (above it), each with its own land cover and melt
    routing (see :class:`~hydrobricks.modules.glacier.PrevahGlacier`). This
    helper extracts the glacier extent (from an ice-thickness raster or a
    glacier-outline shapefile, as ``initialize_glacier_cover_from_extent``),
    splits the glacierized DEM cells at the given elevation, and initializes
    the two covers with their per-unit areas.

    Parameters
    ----------
    catchment
        The (already discretized) catchment object. Its hydro units must
        declare both glacier covers.
    ela
        The equilibrium line altitude [m a.s.l.]: glacierized cells at or
        above it count as firn, below it as ice.
    ice_thickness
        Path to the TIF file containing the glacier thickness in meters.
        Either this or ``glacier_outline`` must be provided (not both).
    glacier_outline
        Path to the SHP file containing the glacier extents. Either this or
        ``ice_thickness`` must be provided (not both).
    ice_cover
        Name of the ice land cover (default 'glacier_ice').
    firn_cover
        Name of the firn land cover (default 'glacier_firn').
    """
    if glacier_outline is None and ice_thickness is None:
        raise DataError(
            "Either glacier_outline or ice_thickness should be provided.",
            data_type="glacier",
            reason="Missing required parameter",
        )
    if glacier_outline is not None and ice_thickness is not None:
        raise DataError(
            "Either glacier_outline or ice_thickness should be provided, not both.",
            data_type="glacier",
            reason="Conflicting parameters",
        )
    if catchment.map_unit_ids is None:
        raise ConfigurationError(
            "Catchment has not been discretized. "
            "Please run create_elevation_bands() first.",
            reason="Catchment not initialized",
        )

    if ice_thickness is not None:
        _, glaciers_mask = extract_ice_thickness_and_mask(catchment, ice_thickness)
        glacier_cells = glaciers_mask > 0
    else:
        glaciers_mask = extract_glacier_mask_from_shapefile(catchment, glacier_outline)
        glacier_cells = glaciers_mask != -9999

    ice_mask = np.zeros(catchment.dem_data.shape)
    ice_mask[glacier_cells & (catchment.dem_data < ela)] = 1
    firn_mask = np.zeros(catchment.dem_data.shape)
    firn_mask[glacier_cells & (catchment.dem_data >= ela)] = 1

    initialize_glacier_cover(
        catchment, _glacier_area_per_unit(catchment, ice_mask), ice_cover
    )
    initialize_glacier_cover(
        catchment, _glacier_area_per_unit(catchment, firn_mask), firn_cover
    )


GLACIER_TABLE_UNITS: dict[str, str] = {
    "band_id": "-",
    "hydro_unit_id": "-",
    "elevation": "m",
    "glacier_area": "m2",
    "glacier_thickness": "m",
    "glacier_thickness_old": "m",
    "glacier_thickness_new": "m",
    "glacier_thickness_diff": "m",
    "dh": "-",
    "normalized_elevation": "-",
}
"""The unit of each known column of the glacier tables (profile and thickness
change). In memory the columns have plain names and hold values in these units."""


def flatten_glacier_table(df: pd.DataFrame, warn: bool = True) -> pd.DataFrame:
    """
    Return a glacier table with plain column names, in the standard units.

    A table whose columns are (name, unit) pairs, as read from a CSV file with two
    header rows or as built by hydrobricks before v0.9.8, has its known columns
    converted to the units of :data:`GLACIER_TABLE_UNITS` and its column names
    reduced to the names. A table with plain names is returned as a copy.

    Parameters
    ----------
    df
        The glacier table.
    warn
        Whether to warn that (name, unit) columns are deprecated in memory. Off for
        tables read from a file, where the second header row holds the units.

    Returns
    -------
    pd.DataFrame
        A copy of the table with plain column names.

    Raises
    ------
    DataError
        If a known column is in a unit that cannot be converted to its standard one.
    """
    labels = list(df.columns)
    if not any(isinstance(label, tuple) for label in labels):
        return df.copy()

    if warn:
        warnings.warn(
            "Glacier tables with (name, unit) columns are deprecated: use plain "
            "column names, with the values in the units of GLACIER_TABLE_UNITS.",
            DeprecationWarning,
            stacklevel=3,
        )

    flat = {}
    for position, label in enumerate(labels):
        name, unit = label if isinstance(label, tuple) else (label, None)
        values = df.iloc[:, position]
        standard = GLACIER_TABLE_UNITS.get(name)
        if standard is not None and unit is not None and standard != "-":
            try:
                unit_enum = get_unit_enum(str(unit))
                # No unit given: the values are in the standard unit.
                if unit_enum not in (Unit.NO_UNIT, get_unit_enum(standard)):
                    values = convert_unit(values.astype(float), unit_enum, standard)
            except DataError as error:
                raise DataError(
                    f'The glacier column "{name}" is given in {unit}, which '
                    f"cannot be converted to {standard}.",
                    data_type="glacier",
                    reason="Unsupported unit",
                ) from error
        flat[name] = values.to_numpy()
    return pd.DataFrame(flat, index=df.index)


def read_glacier_table(path: str | Path) -> pd.DataFrame:
    """
    Read a glacier table (profile or thickness change) from a CSV file.

    The file has a header row with the column names, optionally followed by a row
    with their units. Without the units row, the values must be in the units of
    :data:`GLACIER_TABLE_UNITS`; with it, they are converted to them.

    Parameters
    ----------
    path
        Path to the CSV file.

    Returns
    -------
    pd.DataFrame
        The table, with plain column names.
    """
    second_row = pd.read_csv(path, header=None, nrows=2, dtype=str).iloc[-1]
    has_units = any(not _is_number(cell) for cell in second_row)
    if has_units:
        return flatten_glacier_table(pd.read_csv(path, header=[0, 1]), warn=False)
    return pd.read_csv(path)


def glacier_table_with_units(df: pd.DataFrame) -> pd.DataFrame:
    """
    Return a copy of a glacier table with (name, unit) columns.

    Columns that are not in :data:`GLACIER_TABLE_UNITS` get the unit "-".

    Parameters
    ----------
    df
        The glacier table, with plain column names.

    Returns
    -------
    pd.DataFrame
        The table with two-level columns, as written to CSV files.
    """
    table = df.copy()
    table.columns = pd.MultiIndex.from_tuples(
        [(name, GLACIER_TABLE_UNITS.get(name, "-")) for name in df.columns]
    )
    return table


def save_glacier_table(df: pd.DataFrame, path: str | Path) -> None:
    """
    Save a glacier table to a CSV file, with a header row for the units.

    Parameters
    ----------
    df
        The glacier table, with plain column names.
    path
        Path to the CSV file.
    """
    glacier_table_with_units(df).to_csv(path, index=False)


def _is_number(cell: object) -> bool:
    if pd.isna(cell):
        return True
    try:
        float(cell)
    except (TypeError, ValueError):
        return False
    return True


def initialize_glacier_cover(
    catchment: Catchment, glacier_df: pd.DataFrame, land_cover: str | None = None
) -> None:
    """Initialize the glacier cover of each hydro unit from per-unit glacier areas.

    Aggregates ``glacier_df`` (with ``hydro_unit_id`` and ``glacier_area`` [m2]
    columns) per hydro unit and sets the ``land_cover`` fractions on the catchment,
    so the glacier land cover starts with its actual area. When ``land_cover`` is
    None, the (single) land cover of type ``glacier`` is detected from the catchment.

    Parameters
    ----------
    catchment
        The (already discretized) catchment object.
    glacier_df
        DataFrame with ``hydro_unit_id`` and ``glacier_area`` [m2] columns giving
        the glacier area of each hydro unit.
    land_cover
        Name of the glacier land cover to initialize. If None (default), the single
        land cover of type 'glacier' is detected from the catchment.
    """
    if land_cover is None:
        land_cover = detect_glacier_cover(catchment)
    glacier_df = flatten_glacier_table(glacier_df)
    areas = (
        pd.DataFrame(
            {
                "hydro_unit": glacier_df["hydro_unit_id"].to_numpy(),
                "area": glacier_df["glacier_area"].to_numpy(),
            }
        )
        .groupby("hydro_unit", as_index=False)["area"]
        .sum()
    )
    catchment.initialize_area_from_land_cover_change(land_cover, areas)


def detect_glacier_cover(catchment: Catchment) -> str:
    """Return the name of the (single) land cover of type ``glacier``.

    Parameters
    ----------
    catchment
        The catchment object.

    Returns
    -------
    The name of the land cover of type 'glacier'.

    Raises
    ------
    ConfigurationError
        If there is no glacier cover, or more than one (in which case the caller
        must pass ``land_cover`` explicitly).
    """
    glacier_covers = [
        name
        for name, cover_type in zip(
            catchment.hydro_units.land_cover_names,
            catchment.hydro_units.land_cover_types,
        )
        if cover_type == "glacier"
    ]
    if len(glacier_covers) != 1:
        raise ConfigurationError(
            "Could not determine the glacier land cover automatically "
            f"(found {glacier_covers}); pass land_cover explicitly.",
            item_name="land_cover",
            item_value=glacier_covers,
            reason="Expected exactly one land cover of type 'glacier'",
        )
    return glacier_covers[0]


def _glacier_area_per_unit(
    catchment: Catchment, glaciers_mask: np.ndarray
) -> pd.DataFrame:
    """Compute the glacier area of each hydro unit from a glacier mask.

    Returns a DataFrame with ``hydro_unit_id`` and ``glacier_area`` [m2] columns,
    as expected by ``initialize_glacier_cover``.
    """
    px_area = catchment.get_dem_pixel_area()

    unit_ids = np.unique(catchment.map_unit_ids[glaciers_mask > 0])
    unit_ids = unit_ids[unit_ids != 0]

    rows = []
    for unit_id in unit_ids:
        mask_unit = catchment.map_unit_ids[glaciers_mask > 0] == unit_id
        area = np.count_nonzero(mask_unit) * px_area
        rows.append([unit_id, area])

    return pd.DataFrame(rows, columns=["hydro_unit_id", "glacier_area"])


def _simplify_df_geometries(df: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    # Merge the polygons
    df["new_col"] = 0
    df = df.dissolve(by="new_col", as_index=False)
    # Drop all columns except the geometry
    df = df[["geometry"]]

    return df
