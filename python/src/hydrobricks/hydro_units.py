from __future__ import annotations

import ast
import warnings
from pathlib import Path
from typing import ClassVar

import numpy as np
import pandas as pd

from hydrobricks._exceptions import DataError, DependencyError
from hydrobricks._hydrobricks import SettingsBasin
from hydrobricks._optional import HAS_NETCDF, Dataset
from hydrobricks._units import Unit, convert_unit, csv_has_units_row, get_unit_enum
from hydrobricks.land_covers import GENERIC_COVER_ALIASES

#: The unit of a property without a physical unit (ids, classes, flags).
NO_UNIT = "-"

#: The unit each known property is stored in. A value given in another unit is
#: converted when it is added (e.g. an area in km2 to m2); one given without a unit
#: is taken to be in this unit already.
STANDARD_UNITS: dict[str, str] = {
    "id": NO_UNIT,
    "subbasin": NO_UNIT,
    "area": "m2",
    "elevation": "m",
    "elevation_min": "m",
    "elevation_max": "m",
    "elevation_mean": "m",
    "slope": "deg",
    "slope_min": "deg",
    "slope_max": "deg",
    "aspect": "deg",
    "latitude": "deg",
    "longitude": "deg",
}


def normalize_unit(unit: str | None) -> str:
    """
    The standard spelling of a unit (e.g. 'degrees' -> 'deg', 'km^2' -> 'km2').

    A unit hydrobricks does not know is kept as given; None or an empty unit means
    no unit ('-').
    """
    if unit is None:
        return NO_UNIT
    try:
        unit_enum = get_unit_enum(str(unit))
    except DataError:
        return str(unit)
    if unit_enum == Unit.NO_UNIT:
        return NO_UNIT
    if unit_enum == Unit.FRAC:
        return "fraction"
    return str(unit_enum)


class HydroUnits:
    """
    Class for the hydro units

    Parameters
    ----------
    land_cover_types
        List of land cover types. Default: ['open']
    land_cover_names
        List of land cover names. Default: ['open']
    data
        DataFrame containing the hydro units data.
    units
        The unit of each column of ``data`` (see :meth:`add_property`).

    Attributes
    ----------
    land_cover_types : list[str]
        List of land cover types. Default: ['open']
    land_cover_names : list[str]
        List of land cover names. Default: ['open']
    subbasins : pd.DataFrame | None
        The river network (one row per subbasin: ``id``, ``downstream``, optional
        ``name`` and property columns), set with :meth:`set_subbasins`. None when
        the catchment is a single subbasin.
    """

    FRACTION_PREFIX: ClassVar[str] = "fraction-"
    #: Column of the hydro units giving the subbasin each unit drains to.
    SUBBASIN_COLUMN: ClassVar[str] = "subbasin"
    # Properties loaded from a CSV without being listed in 'other_columns'.
    IMPLICIT_PROPERTIES: ClassVar[tuple[str, ...]] = ("slope", "latitude", "subbasin")

    def __init__(
        self,
        land_cover_types: list[str] | None = None,
        land_cover_names: list[str] | None = None,
        data: pd.DataFrame | None = None,
        units: dict[str, str] | None = None,
    ) -> None:
        """
        Initialize HydroUnits instance.

        Parameters
        ----------
        land_cover_types
            List of land cover type identifiers. If None, defaults to ['open'].
        land_cover_names
            List of land cover display names. If None, defaults to ['open'].
        data
            Pre-existing DataFrame with hydro units data, with at least the 'area'
            and 'elevation' columns. Its columns are either the property names,
            with their units in ``units``, or (property, unit) pairs (the layout of
            the CSV files). If None, creates empty hydro units.
        units
            The unit of each column of ``data``, when its columns are the property
            names. A known property (area, elevation, slope, ...) without a unit is
            taken to be in its standard unit (m2, m, deg, ...); another property
            without a unit is dimensionless.

        Raises
        ------
        ValueError
            If land_cover_types and land_cover_names have different lengths.
        """
        self.settings = SettingsBasin()
        # True once populate_bounded_instance has run; a property added afterwards
        # re-populates the basin so its per-unit values reach the model (spatial
        # parameters).
        self._basin_populated = False
        self._check_land_cover_definitions(land_cover_types, land_cover_names)
        if not land_cover_types:
            land_cover_types = ["open"]
        if not land_cover_names:
            land_cover_names = ["open"]
        self.land_cover_types: list[str] = land_cover_types
        self.land_cover_names: list[str] = land_cover_names
        self.subbasins: pd.DataFrame | None = None
        # The hydro units table, one column per property, and the unit of each.
        self._data: pd.DataFrame = pd.DataFrame(
            columns=[self.FRACTION_PREFIX + name for name in land_cover_names]
        )
        self._units: dict[str, str] = {
            column: "fraction" for column in self._data.columns
        }
        if data is not None:
            self._set_units_data(data, units)

    @property
    def hydro_units(self) -> pd.DataFrame:
        """
        A copy of the hydro units table, one column per property (read-only).

        Editing the copy does not change the hydro units: use :meth:`add_property`.
        See :meth:`get` for the values of one property and :meth:`get_unit` for
        its unit.
        """
        return self._data.copy()

    def to_dataframe(self, with_units: bool = False) -> pd.DataFrame:
        """
        Return a copy of the hydro units table.

        Parameters
        ----------
        with_units
            If True, the columns are (property, unit) pairs, the layout of the CSV
            files. Otherwise, the columns are the property names.

        Returns
        -------
        pd.DataFrame
            The table, one row per hydro unit.
        """
        df = self._data.copy()
        if with_units:
            df.columns = pd.MultiIndex.from_tuples(
                [(column, self._units[column]) for column in df.columns],
                names=["Property", "Unit"],
            )
        return df

    def get(self, prop: str) -> np.ndarray:
        """
        Return the values of a property, one per hydro unit.

        Parameters
        ----------
        prop
            The property name (e.g. 'elevation', 'fraction-glacier').

        Returns
        -------
        np.ndarray
            A copy of the values, in the unit given by :meth:`get_unit`.
        """
        self._check_has(prop)
        return self._data[prop].to_numpy(copy=True)

    def get_unit(self, prop: str) -> str:
        """
        Return the unit of a property.

        The known properties are stored in a standard unit (see
        ``STANDARD_UNITS``): area in m2, elevations in m, slope, aspect and
        coordinates in degrees. Fractions have the unit 'fraction', and a
        dimensionless property '-'.

        Parameters
        ----------
        prop
            The property name.

        Returns
        -------
        str
            The unit.
        """
        self._check_has(prop)
        return self._units[prop]

    def get_units(self) -> dict[str, str]:
        """Return the unit of every property, as {property: unit}."""
        return dict(self._units)

    def _check_has(self, prop: str) -> None:
        if not self.has(prop):
            raise DataError(
                f'The hydro units have no "{prop}" property.',
                data_type="hydro units",
                reason="Missing property",
            )

    def load_from_csv(
        self,
        path: str | Path,
        column_elevation: str | None = None,
        column_area: str | None = None,
        columns_areas: dict[str, str] | None = None,
        other_columns: dict[str, str] | None = None,
    ) -> None:
        """
        Read hydro units properties from CSV file. The file must contain two header
        rows. The first row contains the column names and the second row contains the
        units. The file must contain at minimum the units area.

        Parameters
        ----------
        path
            Path to the CSV file containing hydro units data.
        column_elevation
            Column name containing the elevation values.
            If None, looks for 'elevation' column. Default: None
        column_area
            Column name containing the total area values.
            If None, looks for 'area' column. Default: None
        columns_areas
            Dictionary mapping land cover names to area column names.
            Cannot be used with column_area. Default: None
        other_columns
            Dictionary mapping property names to column names in the CSV file.
            Example: {'slope': 'Slope', 'aspect': 'Aspect'}
            Default: None

        Raises
        ------
        FileNotFoundError
            If the CSV file does not exist.
        ValueError
            If required columns are missing or are inconsistent.
        """
        # Validate parameter conflicts before touching the filesystem
        if column_area is not None and columns_areas is not None:
            raise DataError(
                'The "column_area" and "columns_areas" cannot be '
                "provided at the same time.",
                data_type="hydro units",
                reason="Ambiguous column specification",
            )

        # Load and prepare CSV file
        file_content = pd.read_csv(path, header=[0, 1])
        self._check_column_names(file_content)

        # Validate column configuration
        self._validate_csv_columns(
            file_content, column_elevation, column_area, columns_areas
        )

        # Load required columns
        self._load_id_column(file_content)
        self._load_elevation_column(file_content, column_elevation)

        # Load area data (either single area or per-land-cover areas)
        self._load_area_data(file_content, column_area, columns_areas)

        # Load additional properties. A few are always picked up when the file has
        # them, so that a file written by save_hydro_units_to_csv keeps them
        # without being asked: the slope (the lateral processes, e.g. the snow
        # redistribution, need it) and the latitude (the PET computations).
        other_columns = dict(other_columns or {})
        for prop in self.IMPLICIT_PROPERTIES:
            if prop not in other_columns and prop in file_content.columns:
                other_columns[prop] = prop
        self._load_other_columns(file_content, other_columns)

        # Finalize
        self.populate_bounded_instance()

    def _validate_csv_columns(
        self,
        file_content: pd.DataFrame,
        column_elevation: str | None,
        column_area: str | None,
        columns_areas: dict[str, str] | None,
    ) -> None:
        """
        Validate CSV column configuration for loading hydro units.

        Parameters
        ----------
        file_content
            DataFrame loaded from CSV with multi-level column headers.
        column_elevation
            Custom column name for elevation, if provided.
        column_area
            Single area column name, if provided.
        columns_areas
            Dictionary of land-cover-specific area columns, if provided.

        Raises
        ------
        DataError
            If validation fails due to missing columns or conflicting specifications.
        """
        # Check for required ID column
        if "id" not in file_content.columns:
            raise DataError(
                'The "id" column is required in the file.',
                data_type="hydro units",
                reason="Missing required column",
            )

        # Check for required elevation column (if no custom column name is provided)
        if column_elevation is None and "elevation" not in file_content.columns:
            raise DataError(
                'The "elevation" column is required in the file.',
                data_type="hydro units",
                reason="Missing required column",
            )

    def _load_id_column(self, file_content: pd.DataFrame) -> None:
        """
        Load hydro unit IDs from CSV file content.

        Parameters
        ----------
        file_content
            DataFrame loaded from CSV with multi-level column headers.
        """
        vals, _ = self._get_column_values_unit("id", file_content)
        self._set_column("id", vals, NO_UNIT, set_first=True)

    def _load_elevation_column(
        self, file_content: pd.DataFrame, column_elevation: str | None
    ) -> None:
        """
        Load elevation data from CSV file content.

        Parameters
        ----------
        file_content
            DataFrame loaded from CSV with multi-level column headers.
        column_elevation
            Custom column name for elevation, or None to use default 'elevation'.
        """
        if column_elevation is not None:
            vals, unit = self._get_column_values_unit(column_elevation, file_content)
        else:
            vals, unit = self._get_column_values_unit("elevation", file_content)
        self._set_column("elevation", vals, unit)

    def _load_area_data(
        self,
        file_content: pd.DataFrame,
        column_area: str | None,
        columns_areas: dict[str, str] | None,
    ) -> None:
        """
        Load area data, either as a single total area or per-land-cover areas.

        Parameters
        ----------
        file_content
            DataFrame loaded from CSV with multi-level column headers.
        column_area
            Column name for total area, or None to use default 'area'.
        columns_areas
            Dictionary mapping land cover names to their area columns, or None.
        """
        if columns_areas is not None:
            self._load_land_cover_areas(file_content, columns_areas)
        else:
            self._load_single_area(file_content, column_area)

    def _load_single_area(
        self, file_content: pd.DataFrame, column_area: str | None
    ) -> None:
        """
        Load a single area column and set the (single) land cover to 100%.

        Parameters
        ----------
        file_content
            DataFrame loaded from CSV with multi-level column headers.
        column_area
            Column name for area, or None to use default 'area'.
        """
        if column_area is not None:
            vals, unit = self._get_column_values_unit(column_area, file_content)
        elif "area" in file_content.columns:
            vals, unit = self._get_column_values_unit("area", file_content)
        else:
            raise DataError(
                'The "area" column is required in the file.',
                data_type="hydro units",
                reason="Missing required column",
            )

        self._set_column("area", vals, unit)

        # Set the single land cover to 100% (defaults to the 'open' cover).
        idx = self.FRACTION_PREFIX + self.land_cover_names[0]
        self._set_column(idx, np.ones(len(self._data)), "fraction")

    def _load_land_cover_areas(
        self, file_content: pd.DataFrame, columns_areas: dict[str, str]
    ) -> None:
        """
        Load per-land-cover area columns and compute total area and fractions.

        Parameters
        ----------
        file_content
            DataFrame loaded from CSV with multi-level column headers.
        columns_areas
            Dictionary mapping land cover names to their area column names.

        Raises
        ------
        DataError
            If area units are inconsistent across land cover types.
        """
        self._check_land_cover_areas_match(columns_areas)
        area_values = np.zeros(shape=(len(file_content), len(columns_areas)))
        area_unit = None

        for idx, cover in enumerate(self.land_cover_names):
            area_values[:, idx] = file_content[columns_areas[cover]].values[:, 0]
            area_unit_idx = file_content[columns_areas[cover]].columns.values[0]

            if area_unit is None:
                area_unit = area_unit_idx
            elif area_unit != area_unit_idx:
                raise DataError(
                    "The area units do not match.",
                    data_type="hydro units",
                    reason="Inconsistent units across land covers",
                )

        self._compute_area_portions(area_values, area_unit)

    def _load_other_columns(
        self, file_content: pd.DataFrame, other_columns: dict[str, str] | None
    ) -> None:
        """
        Load additional property columns from CSV file.

        Parameters
        ----------
        file_content
            DataFrame loaded from CSV with multi-level column headers.
        other_columns
            Dictionary mapping property names to column names, or None.
        """
        if other_columns is not None:
            for prop, col in other_columns.items():
                vals, unit = self._get_column_values_unit(col, file_content)
                self._set_column(prop, vals, unit)

    def save_to_csv(self, path: str | Path) -> None:
        """
        Save the hydro units to a csv file.

        Exports the hydro units DataFrame to a CSV file with multi-level header
        containing both property names and units.

        Parameters
        ----------
        path
            Path to the output file.

        Raises
        ------
        ValueError
            If no hydro units data is available.
        """
        if len(self._data) == 0:
            raise DataError(
                "No hydro units to save.",
                data_type="hydro units",
                reason="Empty hydro units",
            )

        # Save to csv file with units in the header
        self.to_dataframe(with_units=True).to_csv(path, header=True, index=False)

    def save_as(self, path: str) -> None:
        """
        Create a file containing the hydro unit properties. Such a file can be used in
        the command-line version of hydrobricks.

        Saves hydro units and land cover information to a netCDF4 file with proper
        dimensions and variable attributes.

        Parameters
        ----------
        path
            Path of the file to create.

        Raises
        ------
        ImportError
            If netcdf4 is not installed.
        """
        if not HAS_NETCDF:
            raise DependencyError(
                "netcdf4 is required to save hydro units to file.",
                package_name="netcdf4",
                operation="HydroUnits.save_as",
                install_command="pip install netcdf4",
            )

        # Create netCDF file
        nc = Dataset(path, "w", "NETCDF4")

        # Global attributes
        nc.version = 1.1
        nc.land_cover_names = self.land_cover_names

        # Dimensions
        nc.createDimension("hydro_units", len(self._data))

        # Variables
        var_id = nc.createVariable("id", "int", ("hydro_units",))
        var_id[:] = self.get("id")

        var_area = nc.createVariable("area", "float32", ("hydro_units",))
        var_area[:] = self.get("area")
        var_area.units = "m2"

        var_elevation = nc.createVariable("elevation", "float32", ("hydro_units",))
        var_elevation[:] = self.get("elevation")
        var_elevation.units = "m"

        for cover_type, cover_name in zip(self.land_cover_types, self.land_cover_names):
            var_cover = nc.createVariable(cover_name, "float32", ("hydro_units",))
            var_cover[:] = self.get(self.FRACTION_PREFIX + cover_name)
            var_cover.units = "fraction"
            var_cover.type = cover_type

        # The subbasin of each unit (1 everywhere without a network).
        var_subbasin = nc.createVariable(self.SUBBASIN_COLUMN, "int", ("hydro_units",))
        if self.has(self.SUBBASIN_COLUMN):
            var_subbasin[:] = self.get(self.SUBBASIN_COLUMN).astype(int)
        else:
            var_subbasin[:] = np.ones(len(self._data), dtype=int)
        var_subbasin.long_name = "subbasin the hydro unit drains to"

        # The river network: the subbasin tree and the subbasin properties.
        if self.subbasins is not None:
            nc.createDimension("subbasins", len(self.subbasins))
            var_ids = nc.createVariable("subbasin_id", "int", ("subbasins",))
            var_ids[:] = self.subbasins["id"].to_numpy()
            var_down = nc.createVariable(
                "subbasin_downstream_id", "int", ("subbasins",)
            )
            var_down[:] = self.subbasins["downstream"].to_numpy()
            var_down.long_name = "downstream subbasin (0: catchment outlet)"
            if "name" in self.subbasins.columns:
                nc.subbasin_names = [str(n) for n in self.subbasins["name"]]
            for column in self.subbasins.columns:
                if column in ("id", "downstream", "name"):
                    continue
                if not pd.api.types.is_numeric_dtype(self.subbasins[column]):
                    continue
                var_prop = nc.createVariable(column, "float64", ("subbasins",))
                var_prop[:] = self.subbasins[column].astype(float).to_numpy()

        nc.close()

    def has(self, prop: str) -> bool:
        """
        Check if the hydro units have a given property.

        Parameters
        ----------
        prop
            The property name to check. Should match a column name in the
            hydro_units DataFrame.

        Returns
        -------
        bool
            True if the property is present, False otherwise.
        """
        return prop in self._data.columns

    def get_ids(self) -> pd.Series:
        """
        Get the hydro unit ids.
        """
        return self._data["id"].copy()

    def add_property(
        self,
        name: str | tuple[str, str],
        values: np.ndarray | list,
        unit: str | None = None,
        set_first: bool = False,
    ) -> None:
        """
        Add a property to the hydro units, or replace it if it exists.

        A known property (see ``STANDARD_UNITS``) is converted to its standard unit
        (e.g. an area in km2 is stored in m2); another property keeps the unit it
        is given in, which the model converts when a process reads it.

        Parameters
        ----------
        name
            The property name (e.g. 'slope'). The former (name, unit) pair is still
            accepted, but deprecated.
        values
            The values, one per hydro unit.
        unit
            The unit of the values (e.g. 'deg', 'mm'). None: the standard unit of a
            known property, otherwise dimensionless ('-').
        set_first
            If True, a new property is added as the first column. Default: False

        Raises
        ------
        DataError
            If the values cannot be converted from the given unit to the standard
            unit of the property.
        """
        if isinstance(name, tuple):
            warnings.warn(
                "Passing a (name, unit) pair to HydroUnits.add_property is "
                "deprecated; pass the name and the unit separately: "
                f"add_property({name[0]!r}, values, unit={name[1]!r}).",
                DeprecationWarning,
                stacklevel=2,
            )
            name, unit = name
        self._set_column(name, values, unit, set_first=set_first)

        # If the basin was already populated, refresh it so the new per-unit property
        # reaches the model (e.g. a spatial parameter added after discretization). Skip
        # when lateral connections exist, as re-populating clears them (they are added
        # separately via set_connectivity); the caller must then re-populate explicitly.
        if self._basin_populated and self.settings.get_lateral_connection_count() == 0:
            self.populate_bounded_instance()

    def remove_property(self, name: str) -> None:
        """
        Remove a property from the hydro units.

        Parameters
        ----------
        name
            The property name.
        """
        self._check_has(name)
        self._data = self._data.drop(columns=name)
        del self._units[name]

    def _set_column(
        self,
        name: str,
        values: np.ndarray | list | float,
        unit: str | None,
        set_first: bool = False,
    ) -> None:
        """Set a column (converted to the standard unit), without re-populating."""
        unit, values = self._to_standard_unit(name, values, unit)
        if np.ndim(values) > 0:
            values = np.asarray(values)
            if values.ndim > 1:
                values = values.reshape(len(values), -1)[:, 0]
            if len(self._data) == 0 and len(values) > 0:
                # The first property sizes the table (the other columns are NaN).
                self._data = self._data.reindex(range(len(values)))
            if len(values) != len(self._data):
                raise DataError(
                    f'The property "{name}" has {len(values)} values for '
                    f"{len(self._data)} hydro units.",
                    data_type="hydro units",
                    reason="Mismatched length",
                )
        if name in self._data.columns:
            self._data[name] = values
        elif set_first:
            self._data.insert(0, name, values)
        else:
            self._data[name] = values
        self._units[name] = unit

    @classmethod
    def _to_standard_unit(
        cls, name: str, values: np.ndarray | list | float, unit: str | None
    ) -> tuple[str, np.ndarray | list | float]:
        """The unit a property is stored in, and its values in that unit."""
        if name.startswith(cls.FRACTION_PREFIX):
            return "fraction", values
        standard = STANDARD_UNITS.get(name)
        if standard is None:
            # Kept as given: the model compares the unit strings when converting.
            return (NO_UNIT if unit in (None, "") else str(unit)), values
        unit = normalize_unit(unit)
        if unit in (standard, NO_UNIT):
            return standard, values
        try:
            values = convert_unit(np.asarray(values, dtype=float), unit, standard)
        except DataError as error:
            raise DataError(
                f'The property "{name}" is given in {unit}, which cannot be '
                f"converted to {standard}.",
                data_type="hydro units",
                reason="Unsupported unit",
            ) from error
        return standard, values

    def get_hydro_unit_count(self) -> int:
        """
        Get the number of hydro units.

        Returns
        -------
        Number of hydro units.
        """
        return len(self._data)

    def check_land_cover_fractions_not_empty(self) -> None:
        """
        Check that the land cover fractions are not empty.

        Validates that all land cover fractions have been defined.
        If there is a single land cover type (e.g. 'open'),
        automatically sets it to 1.0 for all hydro units.

        Raises
        ------
        ValueError
            If any land cover fraction contains NaN values
            (when multiple land cover types exist).
        """
        if len(self.land_cover_names) == 1:
            key = self.FRACTION_PREFIX + self.land_cover_names[0]
            self._set_column(key, 1.0, "fraction")
            return

        for cover_name in self.land_cover_names:
            field_name = self.FRACTION_PREFIX + cover_name
            if self._data[field_name].isnull().any():
                raise DataError(
                    f'The land cover "{cover_name}" contains NaN values.',
                    data_type="land cover",
                    reason="Invalid data with NaN values",
                )

    def initialize_land_cover_fractions(self) -> None:
        """
        Initialize land cover fractions with default values.

        Sets the generic soil land cover fraction ('open', or its 'ground' alias) to
        1.0 and all other land cover types to 0.0 for all hydro units. Used as a
        starting point before applying specific land cover changes.
        """
        # Set the generic soil cover fraction to 1 and the rest to 0
        for cover_name in self.land_cover_names:
            field_name = self.FRACTION_PREFIX + cover_name
            self._set_column(field_name, 0.0, "fraction")
        generic = self.FRACTION_PREFIX + self.get_generic_cover_name()
        self._set_column(generic, 1.0, "fraction")

    #: Generic (soil-bearing) land cover aliases. 'open' is the canonical name; the
    #: others are accepted for backward compatibility. The generic cover absorbs the
    #: residual area when other land cover fractions change.
    GENERIC_COVER_ALIASES = GENERIC_COVER_ALIASES

    def get_generic_cover_name(self) -> str:
        """Return the generic soil land cover name (the one that absorbs residual area).

        Picks the land cover whose name or type is a generic alias ('open', 'ground',
        ...). Falls back to the first land cover if none is explicitly generic.
        """
        for name, cover_type in zip(self.land_cover_names, self.land_cover_types):
            if name in self.GENERIC_COVER_ALIASES or (
                cover_type in self.GENERIC_COVER_ALIASES
            ):
                return name
        return self.land_cover_names[0]

    def add_land_cover(self, name: str, cover_type: str = "generic_land_cover") -> None:
        """
        Register a new land cover on the hydro units.

        Appends the land cover (name + type) and adds its ``fraction-<name>``
        column, initialized to 0.0 for every hydro unit. Existing fractions are left
        untouched, so the generic soil cover keeps absorbing the residual area until
        the new cover's fractions are set (e.g. via
        ``initialize_from_land_cover_change``).

        Parameters
        ----------
        name
            The name of the land cover to add.
        cover_type
            The land cover type identifier (e.g. 'glacier', 'forest', 'open').
            Default: 'generic_land_cover'.

        Raises
        ------
        DataError
            If a land cover with the same name already exists.
        """
        if name in self.land_cover_names:
            raise DataError(
                f"A land cover named '{name}' already exists.",
                data_type="land cover",
                reason="Duplicate land cover name",
            )
        self.land_cover_names.append(name)
        self.land_cover_types.append(cover_type)
        self._set_column(self.FRACTION_PREFIX + name, 0.0, "fraction")

    def initialize_from_land_cover_change(
        self, land_cover_name: str, land_cover_change: pd.DataFrame
    ) -> None:
        """
        Initialize the hydro units from the first values of a land cover
        change dataframe.

        Updates the land cover fractions for specified hydro units based on a
        land cover change dataframe. Automatically adjusts the generic soil land cover
        fraction ('open', or its 'ground' alias) to maintain conservation.

        Must be called before ``Model.setup()``: the fractions set here become the
        model's initial extent, captured at build time. Calling it afterwards updates
        the settings but does not propagate to an already-built model.

        Parameters
        ----------
        land_cover_name
            The name of the land cover to initialize.
        land_cover_change
            The land cover change dataframe with columns 'hydro_unit' and area values.

        Raises
        ------
        ValueError
            If computed land cover fraction is not in the range [0, 1].
        """
        # Land cover fraction column name
        field_name = self.FRACTION_PREFIX + land_cover_name
        open_name = self.FRACTION_PREFIX + self.get_generic_cover_name()

        # Apply land cover fractions one hydro unit at a time (order might differ)
        for _, row in land_cover_change.iterrows():
            id = row["hydro_unit"]
            land_cover_area = row.iloc[1]

            # Get the hydro unit row
            hu_idx = self._data.index[self._data["id"] == id][0]
            hu_area = self._data.at[hu_idx, "area"]

            # Compute the land cover fraction
            fraction = land_cover_area / hu_area
            if not 0 <= fraction <= 1:
                raise DataError(
                    f"Land cover fraction {fraction} for unit {id} is outside [0, 1].",
                    data_type="land cover fraction",
                    reason="Fraction outside valid range",
                )

            # Set the land cover fraction, taking the area from the generic (soil)
            # cover so the unit's fractions still sum to 1.
            self._data.at[hu_idx, field_name] = fraction
            self._data.at[hu_idx, open_name] -= fraction
            open_fraction = self._data.at[hu_idx, open_name]
            if open_fraction < -1e-8:
                raise DataError(
                    f"Initializing '{land_cover_name}' to fraction {fraction:.4g} "
                    f"for unit {id} leaves the generic cover negative "
                    f"({open_fraction:.4g}). This usually means the cover was "
                    f"already initialized (e.g. compute_initial_ice_thickness "
                    f"initializes the glacier cover by default; pass "
                    f"initialize_cover=False to skip it).",
                    data_type="land cover fraction",
                    reason="Generic cover fraction went negative",
                )

        self.populate_bounded_instance()

    def populate_bounded_instance(self) -> None:
        """
        Populate the SettingsBasin instance from current hydro units data.

        Updates the internal SettingsBasin object with current hydro unit properties,
        sorted by elevation in descending order. Includes land cover fractions and
        all custom properties.
        """
        self.settings.clear()

        # The river network (declared subbasins) comes first: the units refer to it.
        if self.subbasins is not None:
            self._populate_subbasins()

        # List properties to be set
        properties = []
        for prop in self._data.columns:
            if prop in ["id", "area", "elevation", self.SUBBASIN_COLUMN]:
                continue
            if self.FRACTION_PREFIX in prop:
                continue
            # The connectivity column (added by calculate_connectivity) holds a dict
            # per unit; it is applied separately via add_lateral_connection in
            # set_connectivity, so it is not a per-unit scalar property here.
            if prop == "connectivity":
                continue
            properties.append(prop)

        # Sort the hydro units by decreasing elevation, and read the columns once.
        hydro_units = self._data.sort_values(by="elevation", ascending=False)
        columns = {column: hydro_units[column].tolist() for column in hydro_units}
        n_units = len(hydro_units)
        subbasin_ids = columns.get(self.SUBBASIN_COLUMN, [1] * n_units)

        for i in range(n_units):
            unit_id = int(columns["id"][i])
            self.settings.add_hydro_unit(
                unit_id,
                float(columns["area"][i]),
                float(columns["elevation"][i]),
                int(subbasin_ids[i]),
            )
            for prop in properties:
                value = columns[prop][i]
                if isinstance(value, str):
                    self.settings.add_hydro_unit_property_str(prop, value)
                else:
                    self.settings.add_hydro_unit_property_double(
                        prop, float(value), self._units[prop]
                    )
            for cover_type, cover_name in zip(
                self.land_cover_types, self.land_cover_names
            ):
                fraction = float(columns[self.FRACTION_PREFIX + cover_name][i])
                if np.isnan(fraction):
                    fraction = 0.0
                # Snap tiny floating-point overshoots into [0, 1] (e.g. the generic
                # cover ending at -1e-17 when the other covers sum to exactly 1).
                if -1e-8 <= fraction < 0:
                    fraction = 0.0
                elif 1 < fraction <= 1 + 1e-8:
                    fraction = 1.0
                if not 0 <= fraction <= 1:
                    raise DataError(
                        f"Land cover '{cover_name}' fraction {fraction:.4g} for "
                        f"hydro unit {unit_id} is outside [0, 1]. The land-cover "
                        f"fractions of a unit must sum to 1; a negative residual "
                        f"usually means a cover area was applied twice (e.g. "
                        f"compute_initial_ice_thickness already initializes the "
                        f"glacier cover by default, so an extra "
                        f"initialize_area_from_land_cover_change double-counts it).",
                        data_type="land cover fraction",
                        reason="Fraction outside valid range",
                    )
                self.settings.add_land_cover(cover_name, cover_type, fraction)

        # Check the tree once the network is declared. Without a table, a 'subbasin'
        # column with several values is only an error at model setup (the table may
        # still be set after loading the units from a CSV).
        if self.subbasins is not None:
            try:
                self.settings.validate_network()
            except ValueError as e:
                raise DataError(
                    f"Invalid river network: {e}",
                    data_type="subbasins",
                    reason="Inconsistent subbasin tree",
                ) from e

        self._basin_populated = True

    def _populate_subbasins(self) -> None:
        """Pass the subbasin table (tree and properties) to the C++ settings."""
        assert self.subbasins is not None
        reserved = {"id", "downstream", "name"}
        for _, row in self.subbasins.iterrows():
            name = str(row["name"]) if "name" in self.subbasins.columns else ""
            self.settings.add_subbasin(int(row["id"]), int(row["downstream"]), name)
            for column in self.subbasins.columns:
                if column in reserved:
                    continue
                value = row[column]
                if isinstance(value, str):
                    self.settings.add_subbasin_property_str(column, value)
                elif pd.notna(value):
                    self.settings.add_subbasin_property_double(column, float(value))

    def set_subbasins(self, subbasins: pd.DataFrame | Path | str) -> None:
        """
        Declare the river network: the subbasins and how they drain into each other.

        The catchment is then a tree of subbasins. Each hydro unit belongs to one
        subbasin through the ``subbasin`` column of the hydro units (loaded from the
        CSV when present, or added with :meth:`add_property`).

        Parameters
        ----------
        subbasins
            A DataFrame, or the path of a single-header CSV file, with one row per
            subbasin and the columns:

            - ``id``: the subbasin ID (positive integer, matching the ``subbasin``
              column of the hydro units);
            - ``downstream``: the ID of the subbasin it drains into, 0 for the
              catchment outlet (exactly one subbasin must have 0);
            - ``name`` (optional): a label, e.g. the gauge name;
            - any other column: a subbasin property (e.g. the reach ``length`` [m]
              and ``slope`` [-]), passed to the model as is.

        Raises
        ------
        DataError
            If the table lacks the required columns or the IDs are not unique.

        Notes
        -----
        The model then runs the subbasins upstream first; the water leaving a subbasin
        enters the reach of its downstream subbasin and reaches its outlet within the
        same time step (or later, with the ``channel_routing`` model option). The
        discharge at each subbasin outlet is available with
        :meth:`hydrobricks.Model.get_subbasin_discharge`.
        """
        if isinstance(subbasins, (str, Path)):
            subbasins = pd.read_csv(subbasins)
        if not isinstance(subbasins, pd.DataFrame):
            raise DataError(
                "The subbasins must be given as a DataFrame or a CSV path.",
                data_type="subbasins",
                reason="Unsupported type",
            )
        table = subbasins.copy()
        table.columns = [str(c).strip() for c in table.columns]
        for column in ("id", "downstream"):
            if column not in table.columns:
                raise DataError(
                    f"The subbasins table needs a '{column}' column.",
                    data_type="subbasins",
                    reason="Missing column",
                )
        table["id"] = table["id"].astype(int)
        table["downstream"] = table["downstream"].fillna(0).astype(int)
        if table["id"].duplicated().any():
            raise DataError(
                "The subbasin IDs must be unique.",
                data_type="subbasins",
                reason="Duplicate subbasin ID",
            )
        if "name" in table.columns:
            table["name"] = table["name"].fillna("").astype(str)
        self.subbasins = table.reset_index(drop=True)
        if self._basin_populated:
            self.populate_bounded_instance()

    def get_subbasin_areas(self) -> pd.DataFrame:
        """
        Get the areas of the subbasins, from the hydro units and the network.

        Returns
        -------
        A DataFrame indexed by subbasin ID with the columns ``local`` (the area of
        the subbasin's own hydro units) and ``drained`` (the area drained at its
        outlet: its own units plus every upstream subbasin), in m². Without a
        declared network, the single subbasin 1 covers the catchment.
        """
        areas = self.get("area").astype(float)
        if self.has(self.SUBBASIN_COLUMN):
            units_subbasin = self.get(self.SUBBASIN_COLUMN).astype(int)
        else:
            units_subbasin = np.ones(len(areas), dtype=int)
        local = pd.Series(areas).groupby(units_subbasin).sum()

        ids = self.get_subbasin_ids()
        table = pd.DataFrame(
            {"local": [float(local.get(i, 0.0)) for i in ids]},
            index=pd.Index(ids, name="subbasin"),
        )
        downstream = (
            dict(zip(self.subbasins["id"].astype(int), self.subbasins["downstream"]))
            if self.subbasins is not None
            else {i: 0 for i in ids}
        )
        drained = dict(table["local"])
        # Every subbasin passes its local area down the tree to all its downstream ones.
        for subbasin_id in ids:
            current = downstream.get(subbasin_id, 0)
            guard = 0
            while current and current in drained and guard < len(ids):
                drained[current] += table.at[subbasin_id, "local"]
                current = downstream.get(current, 0)
                guard += 1
        table["drained"] = [drained[i] for i in ids]
        return table

    def get_subbasin_ids(self) -> list[int]:
        """
        Get the IDs of the subbasins the hydro units drain to.

        Returns
        -------
        The declared subbasin IDs when a network was set, else the distinct values of
        the ``subbasin`` column, else ``[1]`` (the implicit single subbasin).
        """
        if self.subbasins is not None:
            return [int(i) for i in self.subbasins["id"]]
        if self.has(self.SUBBASIN_COLUMN):
            return sorted({int(v) for v in self.get(self.SUBBASIN_COLUMN)})
        return [1]

    def set_connectivity(self, connectivity: pd.DataFrame | Path | str) -> None:
        """
        Set the connectivity of the hydro units.

        Configures how water flows between hydro units by setting lateral connections
        with specified ratios. Can accept connectivity data as a DataFrame
        or load from file.

        Parameters
        ----------
        connectivity
            File or Dataframe containing the connectivity information as generated by
            catchment.calculate_connectivity(): an ``id`` column and a
            ``connectivity`` column. A file may have a second header row with the
            units (as written by hydrobricks) or not.

        Raises
        ------
        TypeError
            If connectivity is not a DataFrame or valid file path.
        ValueError
            If connectivity DataFrame is missing required columns or has invalid values.
        """
        if isinstance(connectivity, (str, Path)):
            skip = [1] if csv_has_units_row(connectivity) else None
            connectivity = pd.read_csv(connectivity, header=0, skiprows=skip)

        if not isinstance(connectivity, pd.DataFrame):
            raise DataError(
                "The connectivity must be a pandas DataFrame.",
                data_type="connectivity",
                reason="Invalid data type",
            )

        if any(isinstance(label, tuple) for label in connectivity.columns):
            warnings.warn(
                "A connectivity table with (name, unit) columns is deprecated: use "
                'plain "id" and "connectivity" columns, as calculate_connectivity '
                "returns them.",
                DeprecationWarning,
                stacklevel=2,
            )
            connectivity = connectivity.copy()
            connectivity.columns = [
                label[0] if isinstance(label, tuple) else label
                for label in connectivity.columns
            ]

        if not all(col in connectivity.columns for col in ["id", "connectivity"]):
            raise DataError(
                'The connectivity DataFrame must contain "id" '
                'and "connectivity" columns.',
                data_type="connectivity",
                reason="Missing required columns",
            )

        unit_ids = set(self.get("id").tolist())

        # Loop through the rows and set the connectivity to the basin settings
        for hydro_unit_id, connectivity_val in zip(
            connectivity["id"].to_numpy(), connectivity["connectivity"].to_numpy()
        ):
            hydro_unit_id = int(hydro_unit_id)

            if isinstance(connectivity_val, str):
                connectivity_val = ast.literal_eval(connectivity_val)

            if not connectivity_val:
                continue

            # Extract connected unit IDs and their ratios
            connected_units = {int(k): float(v) for k, v in connectivity_val.items()}

            # Check that the sum of ratios is 1
            total_ratio = sum(connected_units.values())
            if not np.isclose(total_ratio, 1.0):
                raise DataError(
                    f"The sum of connectivity ratios for hydro unit {hydro_unit_id} "
                    f"is {total_ratio}, which is not equal to 1.",
                    data_type="connectivity",
                    reason="Invalid connectivity ratios sum",
                )

            for connected_unit_id, ratio in connected_units.items():
                if connected_unit_id == hydro_unit_id:
                    raise DataError(
                        f"Hydro unit {hydro_unit_id} cannot be connected to itself.",
                        data_type="connectivity",
                        reason="Self-connection not allowed",
                    )
                if ratio < 0:
                    raise DataError(
                        f"Negative connectivity ratio {ratio} for hydro unit "
                        f"{hydro_unit_id} and connected unit {connected_unit_id}.",
                        data_type="connectivity",
                        reason="Negative connectivity ratio",
                    )
                elif ratio > 1:
                    raise DataError(
                        f"Connectivity ratio {ratio} for hydro unit "
                        f"{hydro_unit_id} and connected unit "
                        f"{connected_unit_id} cannot be greater than 1.",
                        data_type="connectivity",
                        reason="Ratio exceeds maximum value",
                    )

                if hydro_unit_id not in unit_ids:
                    raise DataError(
                        f"Hydro unit {hydro_unit_id} not found in hydro units.",
                        data_type="connectivity",
                        reason="Undefined hydro unit",
                    )
                if connected_unit_id not in unit_ids:
                    raise DataError(
                        f"Connected hydro unit {connected_unit_id} "
                        f"not found in hydro units.",
                        data_type="connectivity",
                        reason="Undefined connected hydro unit",
                    )

                # Add the connectivity to the settings
                self.settings.add_lateral_connection(
                    hydro_unit_id, connected_unit_id, ratio
                )

    @staticmethod
    def _check_column_names(file_content: pd.DataFrame) -> None:
        """
        Validate and rename columns in a DataFrame read from CSV.

        Renames unnamed or invalid columns to numeric indices, and converts unit
        names to standardized enum format.

        Parameters
        ----------
        file_content
            DataFrame with multi-level column index (name, unit).

        Notes
        -----
        Modifies the DataFrame in-place by updating its column index.
        """
        # Rename unnamed columns to 'No Unit'
        new_column_names = []
        for i, col in enumerate(file_content.columns):
            name = col[0]
            if name is None or name in ["-", "", " "] or "Unnamed" in name:
                name = f"{i}"
            unit = str(get_unit_enum(col[1]))
            if unit == "no_unit":
                unit = "-"
            new_column_names.append((name, unit))

        file_content.columns = pd.MultiIndex.from_tuples(new_column_names)

    @staticmethod
    def _get_column_values_unit(
        column_name: str, df: pd.DataFrame
    ) -> tuple[np.ndarray, str]:
        """
        Extract column values and unit from a DataFrame with multi-level columns.

        Parameters
        ----------
        column_name
            Name of the column to extract.
        df
            DataFrame with multi-level column index (name, unit).

        Returns
        -------
        tuple[np.ndarray, str]
            Tuple containing:
            - Flattened numpy array of column values
            - Unit string from the column header
        """
        col = df.loc[:, column_name]
        unit = col.columns.values[0]
        return col.values.flatten(), unit

    def _check_land_cover_areas_match(self, columns_areas: dict[str, str]) -> None:
        """
        Validate that provided land cover area columns match defined land cover names.

        Parameters
        ----------
        columns_areas
            Dictionary mapping land cover names to column names in the data.

        Raises
        ------
        DataError
            If the number of columns doesn't match land cover names or if a land cover
            name is not found in the defined land covers.
        """
        if len(columns_areas) != len(self.land_cover_names):
            raise DataError(
                'The length of the provided "columns_areas" does not match '
                f"the number of land covers ({len(self.land_cover_names)}).",
                data_type="land cover",
                reason="Mismatched land cover count",
            )
        for col in columns_areas:
            if col not in self.land_cover_names:
                raise DataError(
                    f'The land cover "{col}" was not found in the '
                    f"defined land covers.",
                    data_type="land cover",
                    reason="Undefined land cover",
                )

    def _compute_area_portions(self, area_values: np.ndarray, area_unit: str) -> None:
        """
        Compute and store land cover area portions for hydro units.

        Calculates the total area for each hydro unit and computes normalized
        land cover fractions. Stores results in the hydro_units DataFrame.

        Parameters
        ----------
        area_values
            2D array of area values per land cover type and hydro unit.
            Shape: (num_units, num_land_covers)
        area_unit
            Unit string for the area values (e.g., 'm2', 'km2').
        """
        # Compute total area
        area = np.sum(area_values, axis=1)

        # Normalize land covers
        fractions = area_values / area[:, None]

        # Insert the results in the table
        self._set_column("area", area, area_unit)
        for idx, cover_name in enumerate(self.land_cover_names):
            field_name = self.FRACTION_PREFIX + cover_name
            self._set_column(field_name, fractions[:, idx], "fraction")

    def _set_units_data(
        self, data: pd.DataFrame, units: dict[str, str] | None = None
    ) -> None:
        """
        Set hydro units data from a pre-existing DataFrame.

        Stores the columns (converted to their standard units), validates the
        required ones, and populates land cover fractions and settings.

        Parameters
        ----------
        data
            DataFrame with required columns 'area' and 'elevation'. If 'id' is
            missing, it will be auto-generated. Its columns are either the property
            names or (property, unit) pairs.
        units
            The unit of each column, when the columns are the property names.

        Raises
        ------
        DataError
            If required columns ('area', 'elevation') are missing, or a unit
            cannot be converted.
        """
        if not isinstance(data, pd.DataFrame):
            raise DataError(
                "The hydro units data must be a pandas DataFrame.",
                data_type="hydro units",
                reason="Invalid data type",
            )

        if data.columns.nlevels > 1:
            columns = [(str(col[0]), str(col[1])) for col in data.columns]
        else:
            units = units or {}
            columns = [(str(col), units.get(str(col))) for col in data.columns]

        names = [name for name, _ in columns]
        for required in ("area", "elevation"):
            if required not in names:
                raise DataError(
                    f'The "{required}" column is required in the hydro units data.',
                    data_type="hydro units",
                    reason="Missing required column",
                )

        self._data = pd.DataFrame(index=range(len(data)))
        self._units = {}
        if "id" not in names:
            self._set_column("id", np.arange(1, 1 + len(data)), NO_UNIT)
        for position, (name, unit) in enumerate(columns):
            self._set_column(name, data.iloc[:, position].to_numpy(), unit)

        generic = self.FRACTION_PREFIX + self.get_generic_cover_name()
        if generic not in self._data.columns:
            self._set_column(generic, np.ones(len(self._data)), "fraction")
        self.populate_bounded_instance()

    @staticmethod
    def _check_land_cover_definitions(
        land_cover_types: list[str] | None, land_cover_names: list[str] | None
    ) -> None:
        """
        Validate land cover types and names consistency.

        Ensures that if either land cover types or names are provided, both must be
        provided and they must have matching lengths.

        Parameters
        ----------
        land_cover_types
            List of land cover type identifiers, or None.
        land_cover_names
            List of land cover display names, or None.

        Raises
        ------
        ValueError
            If one is provided without the other, or if they have different lengths.
        """
        if land_cover_types is None and land_cover_names is None:
            return

        if land_cover_names is None or land_cover_types is None:
            raise DataError(
                "The land cover name or type is undefined.",
                data_type="land cover",
                reason="Missing land cover specification",
            )

        if len(land_cover_names) != len(land_cover_types):
            raise DataError(
                "The length of the land cover types & names do not match.",
                data_type="land cover",
                reason="Mismatched types and names",
            )
