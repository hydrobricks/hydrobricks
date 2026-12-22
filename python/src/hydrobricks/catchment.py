from __future__ import annotations

import logging
import warnings
from functools import wraps
from pathlib import Path
from typing import Any, Callable, TypeVar

import numpy as np
import pandas as pd

from hydrobricks._exceptions import ConfigurationError, DataError
from hydrobricks._optional import (
    HAS_GEOPANDAS,
    HAS_PYPROJ,
    HAS_RASTERIO,
    HAS_SHAPELY,
    gpd,
    pyproj,
    rasterio,
    shapely,
)
from hydrobricks._utils import compute_area
from hydrobricks.hydro_units import HydroUnits
from hydrobricks.soils import SoilClassTables, get_soil_class_tables

logger = logging.getLogger(__name__)

warnings.filterwarnings("ignore", category=DeprecationWarning, module="shapely.geos")
warnings.filterwarnings("ignore", category=DeprecationWarning, module="pyogri")

if HAS_SHAPELY:
    from shapely.geometry import mapping

if HAS_RASTERIO:
    from rasterio.mask import mask

# Type variable for lazy property decorator
T = TypeVar("T")


def lazy_property(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator for lazy-loaded properties that are instantiated on first access.

    This decorator enables on-demand loading of expensive or optional objects,
    improving startup performance and allowing graceful handling of missing
    optional dependencies.

    Parameters
    ----------
    func
        Property method that returns an instance of a preprocessing module.

    Returns
    -------
    Callable
        Decorated property method that caches the result after first access.

    Examples
    --------
    >>> @lazy_property
    ... def topography(self) -> CatchmentTopography:
    ...     return CatchmentTopography(self)
    """
    cache_attr = f"_{func.__name__}"

    @wraps(func)
    def wrapper(self) -> T:
        cached = getattr(self, cache_attr, None)
        if cached is None:
            cached = func(self)
            setattr(self, cache_attr, cached)
        return cached

    return property(wrapper)


class Catchment:
    """
    Creation of catchment-related data

    Parameters
    ----------
    outline
        Path to the outline of the catchment.
    land_cover_types
        The land cover types of the catchment.
    land_cover_names
        The land cover names of the catchment.
    hydro_units_data
        The hydro units data of the catchment.

    Attributes
    ----------
    area : float
        The area of the catchment.
    crs : str
        The crs of the catchment outline.
    outline : shapely.geometry.Polygon
        The outline of the catchment.
    dem : rasterio.DatasetReader
        The DEM of the catchment [m].
    dem_data : np.ndarray
        The masked DEM data of the catchment.
    slope : np.ndarray
        The slope map of the catchment [degrees].
    aspect : np.ndarray
        The aspect map of the catchment.
    map_unit_ids : np.ndarray
        The unit ids as a numpy array matching the DEM extent.
    map_subbasin_ids : np.ndarray
        The subbasin ids as a numpy array matching the DEM extent (after
        :meth:`delineate_subbasins`).
    hydro_units : HydroUnits
        The hydro units of the catchment.
    """

    def __init__(
        self,
        outline: str | Path | None = None,
        land_cover_types: list[str] | None = None,
        land_cover_names: list[str] | None = None,
        hydro_units_data: pd.DataFrame | None = None,
    ) -> None:
        # Check that the required packages are installed
        if not HAS_RASTERIO:
            raise ImportError("rasterio is required to do this.")
        if not HAS_GEOPANDAS:
            raise ImportError("geopandas is required to do this.")
        if not HAS_SHAPELY:
            raise ImportError("shapely is required to do this.")

        # Check that the outline file exists if provided
        if outline is not None and not Path(outline).is_file():
            raise DataError(
                f"File {outline} does not exist.",
                data_type="catchment outline file",
                reason="File not found",
            )

        self.area: float | None = None
        self.crs: str | None = None
        self.outline: list | None = None
        self.dem: rasterio.DatasetReader | None = None
        self.dem_path: Path | None = None
        self.dem_data: np.ndarray | None = None
        self._dem_memfile: Any = None
        self.attributes: dict[str, dict] = {}
        self.map_unit_ids: np.ndarray | None = None
        self.map_subbasin_ids: np.ndarray | None = None
        self.hydro_units: HydroUnits = HydroUnits(
            land_cover_types, land_cover_names, hydro_units_data
        )

        self._extract_outline(outline)
        self._extract_area(outline)

    def __enter__(self):
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit - closes all resources."""
        self.close()
        return False

    def close(self) -> None:
        """
        Close all open resources (DEM dataset and MemoryFiles).

        Called automatically when using the catchment as a context manager,
        or can be called manually to explicitly release resources.

        Examples
        --------
        Using as context manager (recommended):

        >>> with Catchment(outline='boundary.shp') as catchment:
        ...     catchment.extract_dem('dem.tif')

        Manual cleanup:

        >>> catchment = Catchment(outline='boundary.shp')
        >>> try:
        ...     catchment.extract_dem('dem.tif')
        ... finally:
        ...     catchment.close()
        """
        self._close_dem()
        self._close_attribute_memfiles()

    def _close_dem(self) -> None:
        """Close the main DEM dataset (and its MemoryFile when cropped)."""
        if self.dem is not None:
            try:
                self.dem.close()
                self.dem = None
            except (OSError, ValueError, AttributeError) as e:
                logger.warning(f"Error closing DEM dataset: {e}", exc_info=True)
        if self._dem_memfile is not None:
            try:
                self._dem_memfile.close()
                self._dem_memfile = None
            except (OSError, ValueError, AttributeError) as e:
                logger.warning(f"Error closing DEM MemoryFile: {e}", exc_info=True)

    def _close_attribute_memfiles(self) -> None:
        """Close all MemoryFiles kept with attributes."""
        if isinstance(self.attributes, dict):
            for attr_name, entry in self.attributes.items():
                try:
                    if (
                        isinstance(entry, dict)
                        and "memfile" in entry
                        and entry["memfile"] is not None
                    ):
                        entry["memfile"].close()
                        entry["memfile"] = None
                except (OSError, ValueError, AttributeError) as e:
                    logger.warning(
                        f"Error closing MemoryFile for attribute "
                        f"'{attr_name}': {e}",
                        exc_info=True,
                    )

    def __del__(self) -> None:
        """Fallback cleanup when object is garbage collected."""
        try:
            self.close()
        except Exception as e:
            logger.debug(f"Error during __del__ cleanup: {e}", exc_info=True)

    @lazy_property
    def topography(self) -> Any:
        """
        Lazy-loaded topography analysis module.

        Returns
        -------
        CatchmentTopography
            Topography processor for the catchment, loaded on first access.
        """
        from hydrobricks.preprocessing import CatchmentTopography

        return CatchmentTopography(self)

    @lazy_property
    def discretization(self) -> Any:
        """
        Lazy-loaded discretization module.

        Returns
        -------
        CatchmentDiscretization
            Discretization processor for the catchment, loaded on first access.
        """
        from hydrobricks.preprocessing import CatchmentDiscretization

        return CatchmentDiscretization(self)

    @lazy_property
    def connectivity(self) -> Any:
        """
        Lazy-loaded connectivity module.

        Returns
        -------
        CatchmentConnectivity
            Connectivity processor for the catchment, loaded on first access.
        """
        from hydrobricks.preprocessing import CatchmentConnectivity

        return CatchmentConnectivity(self)

    @lazy_property
    def network(self) -> Any:
        """
        Lazy-loaded river network delineation module.

        Returns
        -------
        CatchmentNetwork
            Subbasin delineation processor for the catchment, loaded on first access.
        """
        from hydrobricks.preprocessing import CatchmentNetwork

        return CatchmentNetwork(self)

    @lazy_property
    def solar_radiation(self) -> Any:
        """
        Lazy-loaded solar radiation module.

        Returns
        -------
        PotentialSolarRadiation
            Solar radiation processor for the catchment, loaded on first access.
        """
        from hydrobricks.preprocessing import PotentialSolarRadiation

        return PotentialSolarRadiation(self)

    @lazy_property
    def land_cover(self) -> Any:
        """
        Lazy-loaded land-cover extraction module.

        Returns
        -------
        CatchmentLandCover
            Land-cover extraction processor for the catchment, loaded on first access.
        """
        from hydrobricks.preprocessing import CatchmentLandCover

        return CatchmentLandCover(self)

    def extract_dem(
        self,
        raster_path: str | Path,
        crop: bool = True,
        margin: float = 1000.0,
        snap: float = 1000.0,
    ) -> bool:
        """
        Extract the DEM data for the catchment. Does not handle change in coordinates.

        By default only the window covering the catchment is read, so a country-wide
        DEM can be used directly: every later step (slope/aspect, potential radiation,
        discretization, attribute rasters resampled onto the DEM grid) then works on
        the catchment window instead of the full raster.

        Parameters
        ----------
        raster_path
            Path of the DEM raster file.
        crop
            Restrict the DEM to the catchment outline plus a margin (see below)
            instead of keeping the full raster extent. Ignored when the catchment
            has no outline. Default: True.
        margin
            Minimum margin kept around the outline, in the units of the CRS (metres
            for a projected CRS; converted from metres for a geographic one). The
            margin must be large enough for the neighbourhood-based computations
            (slope, aspect, cast shadows). Default: 1000.
        snap
            Round the cropped extent outwards to a multiple of this value, in the
            units of the CRS, so the window does not depend on the exact outline
            (0 or None disables it; always disabled for a geographic CRS).
            Default: 1000.

        Returns
        -------
        bool
            True if extraction was successful, False otherwise.

        Raises
        ------
        FileNotFoundError
            If the raster file does not exist.
        """
        self.dem, self.dem_data = self._extract_raster(
            raster_path, crop=crop, margin=margin, snap=snap
        )
        if self.dem is None:
            return False

        self.dem_path = Path(raster_path)

        return True

    def _padded_outline_bounds(
        self, src: rasterio.DatasetReader, margin: float, snap: float | None
    ) -> tuple[float, float, float, float] | None:
        """The outline bounding box, padded by 'margin' and snapped to 'snap'.

        Returns None when there is no outline to pad around.
        """
        if not self.outline:
            return None

        bounds = shapely.geometry.MultiPolygon(self.outline).bounds
        min_x, min_y, max_x, max_y = bounds

        # A geographic CRS gets the margin converted from metres, and no snapping
        # (a degree grid would be meaningless).
        if src.crs is not None and not src.crs.is_projected:
            margin = margin / 111320.0
            snap = None
        elif src.crs is not None and src.crs.linear_units not in (
            "metre",
            "meter",
            "m",
            "unknown",
        ):
            # An unexpected linear unit: keep the margin but do not snap, as the
            # snapping distance is expressed in metres.
            snap = None

        min_x, min_y = min_x - margin, min_y - margin
        max_x, max_y = max_x + margin, max_y + margin

        if snap:
            min_x = np.floor(min_x / snap) * snap
            min_y = np.floor(min_y / snap) * snap
            max_x = np.ceil(max_x / snap) * snap
            max_y = np.ceil(max_y / snap) * snap

        return float(min_x), float(min_y), float(max_x), float(max_y)

    def _crop_raster_to_outline(
        self, src: rasterio.DatasetReader, margin: float, snap: float | None
    ) -> rasterio.DatasetReader:
        """Reopen a raster restricted to the padded outline bounding box.

        Reads only the corresponding window and serves it from a MemoryFile, so the
        returned dataset behaves like the original one (transform, resolution, CRS)
        on the catchment window only. The original dataset is closed. When the window
        already covers the whole raster, the raster is returned untouched.
        """
        bounds = self._padded_outline_bounds(src, margin, snap)
        if bounds is None:
            return src

        # Pixel indices of the padded bounding box, clamped to the raster.
        inverse = ~src.transform
        cols, rows = zip(
            *(
                (
                    inverse.a * x + inverse.b * y + inverse.c,
                    inverse.d * x + inverse.e * y + inverse.f,
                )
                for x in (bounds[0], bounds[2])
                for y in (bounds[1], bounds[3])
            )
        )
        col_off = max(0, int(np.floor(min(cols))))
        row_off = max(0, int(np.floor(min(rows))))
        col_end = min(src.width, int(np.ceil(max(cols))))
        row_end = min(src.height, int(np.ceil(max(rows))))

        if col_end <= col_off or row_end <= row_off:
            raise DataError(
                f"The catchment outline does not overlap the raster "
                f"{src.name} (raster bounds: {tuple(src.bounds)}).",
                data_type="raster file",
                reason="Extent mismatch",
            )
        covers_all = (
            col_off == 0
            and row_off == 0
            and col_end == src.width
            and row_end == src.height
        )
        if covers_all:
            return src

        window = rasterio.windows.Window(
            col_off, row_off, col_end - col_off, row_end - row_off
        )
        logger.debug(
            f"Cropping the DEM from {src.width}x{src.height} to "
            f"{int(window.width)}x{int(window.height)} cells around the catchment."
        )
        data = src.read(1, window=window)
        profile = src.profile
        profile.update(
            count=1,
            height=int(window.height),
            width=int(window.width),
            transform=src.window_transform(window),
        )
        # The window is written untiled: a block size inherited from a tiled
        # source raster would be rejected (and warned about) on every later write
        # of a raster derived from this profile.
        profile.pop("blockxsize", None)
        profile.pop("blockysize", None)
        profile["tiled"] = False
        memfile = rasterio.io.MemoryFile()
        with memfile.open(**profile) as dataset:
            dataset.write(data, 1)
        src.close()
        self._dem_memfile = memfile

        return memfile.open()

    def extract_attribute_raster(
        self,
        raster_path: str | Path,
        attr_name: str,
        resample_to_dem_resolution: bool = True,
        resampling: str = "average",
        replace_nans_by_zeros: bool = True,
        reproject_crs: bool = False,
    ) -> bool:
        """
        Extract spatial attributes (raster) for the catchment.

        Parameters
        ----------
        raster_path
            Path of the raster file containing the attribute data.
        attr_name
            Name of the attribute to store in self.attributes dictionary.
        resample_to_dem_resolution
            If True, resample the attribute raster to DEM resolution.
            Default: True
        resampling
            Resampling method to use when resample_to_dem_resolution is True.
            Options: 'nearest', 'bilinear', 'cubic', 'cubic_spline', 'lanczos',
            'average', 'mode', 'gauss', 'max', 'min', 'med', 'q1', 'q3', 'sum', 'rms'
            Default: 'average'
        replace_nans_by_zeros
            If True, replace NaN values with zero in the output raster.
            Default: True
        reproject_crs
            If True, the raster is warped onto the DEM grid even when its CRS differs
            from the catchment CRS (the raster is not required to match the catchment
            CRS and is not masked by the outline beforehand). Use this for datasets
            provided in a different CRS, e.g. ESA WorldCover (EPSG:4326) against a
            projected DEM. Implies resampling onto the DEM grid. Default: False

        Returns
        -------
        bool
            True if extraction was successful, False otherwise.

        Raises
        ------
        FileNotFoundError
            If the raster file does not exist.
        ValueError
            If the resampling method is not recognized.
        """
        src, data = self._extract_raster(raster_path, reproject_crs=reproject_crs)
        if src is None:
            return False

        if replace_nans_by_zeros:
            data[np.isnan(data)] = 0

        if resample_to_dem_resolution or reproject_crs:
            memfile = None
            if resampling == "nearest":
                resampling_id = 0
            elif resampling == "bilinear":
                resampling_id = 1
            elif resampling == "cubic":
                resampling_id = 2
            elif resampling == "cubic_spline":
                resampling_id = 3
            elif resampling == "lanczos":
                resampling_id = 4
            elif resampling == "average":
                resampling_id = 5
            elif resampling == "mode":
                resampling_id = 6
            elif resampling == "gauss":
                resampling_id = 7
            elif resampling == "max":
                resampling_id = 8
            elif resampling == "min":
                resampling_id = 9
            elif resampling == "med":
                resampling_id = 10
            elif resampling == "q1":
                resampling_id = 11
            elif resampling == "q3":
                resampling_id = 12
            elif resampling == "sum":
                resampling_id = 13
            elif resampling == "rms":
                resampling_id = 14
            else:
                raise ConfigurationError(
                    f"Unknown resampling method: {resampling}",
                    item_name="resampling",
                    item_value=resampling,
                    reason="Unknown method",
                )

            # Resample the attribute to the DEM resolution
            # Ensure a DEM has been loaded to resample to
            if self.dem is None or self.dem_data is None:
                raise DataError(
                    "DEM must be loaded before resampling an attribute raster.",
                    data_type="DEM",
                    reason="DEM not loaded",
                )

            # Allocate a fresh destination buffer so we don't overwrite self.dem_data
            dest = np.empty_like(self.dem_data, dtype=data.dtype)
            rasterio.warp.reproject(
                source=data,
                destination=dest,
                src_transform=src.transform,
                dst_transform=self.dem.transform,
                src_crs=src.crs,
                dst_crs=self.dem.crs,
                resampling=resampling_id,
            )
            data = dest

            # Create a MemoryFile to store the reprojected data and keep it open
            memfile = rasterio.io.MemoryFile()
            dataset = memfile.open(
                driver="GTiff",
                height=data.shape[0],
                width=data.shape[1],
                count=1,
                dtype=data.dtype,
                crs=self.dem.crs,
                transform=self.dem.transform,
            )
            try:
                dataset.write(data, 1)
                dataset.close()
                # Open the dataset as a rasterio object for reading
                src = memfile.open()
            except (OSError, ValueError, rasterio.errors.RasterioIOError) as e:
                # Clean up on error
                try:
                    dataset.close()
                except (OSError, ValueError, AttributeError):
                    logger.debug(
                        "Could not close dataset during error cleanup", exc_info=True
                    )
                try:
                    memfile.close()
                except (OSError, ValueError, AttributeError):
                    logger.debug(
                        "Could not close memfile during error cleanup", exc_info=True
                    )
                logger.error(f"Error writing to MemoryFile: {e}", exc_info=True)
                raise

        # Store the MemoryFile with the attribute so it stays alive (if created)
        entry = {"src": src, "data": data}
        if memfile is not None:
            entry["memfile"] = memfile

        self.attributes[attr_name] = entry

        return True

    def extract_unit_property_from_raster(
        self,
        raster_path: str | Path,
        name: str,
        unit: str = "-",
        reclassify: dict | None = None,
        statistic: str = "mean",
        resampling: str | None = None,
        reproject_crs: bool = False,
    ) -> np.ndarray:
        """
        Add a hydro unit property from a raster (e.g. a soil map).

        The raster is warped onto the DEM grid, optionally reclassified from class
        codes to physical values, and aggregated over the cells of each hydro unit.
        The result becomes a hydro-unit property, which a parameter can then follow
        per unit through ``ParameterSet.set_spatial``.

        Parameters
        ----------
        raster_path
            Path of the raster file.
        name
            Name of the hydro unit property to create. The warped raster is also
            kept under this name in ``self.attributes``.
        unit
            Unit of the property (e.g. '%', 'm'), as shown in the hydro units table.
        reclassify
            Mapping of the raster class codes to the values to aggregate, for a map
            given as classes rather than as values (e.g.
            :data:`~hydrobricks.soils.SWISS_SOIL_SUITABILITY_AWC_CLASSES`). Cells
            whose code is not in the mapping are ignored. The cell values are rounded
            to the nearest integer before the lookup. Default: None = the raster already
            holds the values.
        statistic
            Statistic aggregating the cells of a unit. Only 'mean' is supported.
        resampling
            Resampling method used to warp the raster onto the DEM grid. Defaults to
            'nearest' when 'reclassify' is given (class codes must not be averaged)
            and to 'average' otherwise.
        reproject_crs
            If True, the raster may be in another CRS than the catchment.

        Returns
        -------
        The value of each hydro unit, in the order of the hydro units table.

        Raises
        ------
        ConfigurationError
            If the catchment has not been discretized, or the statistic is unknown.
        """
        if statistic != "mean":
            raise ConfigurationError(
                "Only the 'mean' statistic is supported.",
                item_name="statistic",
                item_value=statistic,
                reason="Unsupported statistic",
            )
        if self.map_unit_ids is None:
            raise ConfigurationError(
                "Catchment has not been discretized. "
                "Please run create_elevation_bands() or discretize_by() first.",
                reason="Catchment not discretized",
            )

        if resampling is None:
            resampling = "nearest" if reclassify else "average"

        self.extract_attribute_raster(
            raster_path,
            name,
            resampling=resampling,
            replace_nans_by_zeros=False,
            reproject_crs=reproject_crs,
        )
        data = self.attributes[name]["data"].astype(float)

        if reclassify:
            codes = np.rint(data)
            values = np.full(data.shape, np.nan)
            for code, value in reclassify.items():
                values[codes == code] = value
            data = values

        unit_ids = np.unique(self.map_unit_ids)
        unit_ids = unit_ids[unit_ids != 0]
        res = []
        for unit_id in unit_ids:
            cells = data[self.map_unit_ids == unit_id]
            cells = cells[~np.isnan(cells)]
            # A unit can fall entirely outside the raster, or on classes that the
            # reclassification does not cover.
            res.append(float(np.mean(cells)) if cells.size else np.nan)

        res_arr = np.array(res)
        # Extracting a property again replaces it (and its unit).
        self.hydro_units.add_property(name, res_arr, unit)

        return res_arr

    def extract_soil_properties(
        self,
        available_water_content: str | Path | None = None,
        soil_depth: str | Path | None = None,
        conductivity: str | Path | None = None,
        reclassify: str | SoilClassTables | dict[str, dict] | None = None,
        conductivity_unit: str | None = None,
    ) -> None:
        """
        Add the soil properties of the hydro units from soil maps.

        A convenience over :meth:`extract_unit_property_from_raster` naming the
        properties the models expect: ``awc`` [%], ``soil_depth`` [m] and
        ``conductivity``. The first two feed
        :meth:`~hydrobricks.models.PrevahUniBE.apply_cover_field_capacity` (the
        soil moisture capacity) and the third
        :meth:`~hydrobricks.models.PrevahUniBE.apply_cover_percolation` (PREVAH's
        KWPER percolation factor). :mod:`hydrobricks.soils` helps to get these
        rasters from layered or texture-only soil products.

        Parameters
        ----------
        available_water_content
            Path of the raster of the available water content of the soil [Vol-%].
        soil_depth
            Path of the raster of the soil depth [m].
        conductivity
            Path of the raster of the soil hydraulic conductivity.
        reclassify
            How to turn class codes into values, for maps given as classes: the
            name of a supported soil map (a key of
            :data:`~hydrobricks.soils.SOIL_CLASS_TABLES`, e.g.
            'swiss_soil_suitability'), its
            :class:`~hydrobricks.soils.SoilClassTables`, or a dict giving a mapping
            per property, keyed by 'available_water_content', 'soil_depth' and
            'conductivity'. A property without a table is read as values. Default:
            None = the rasters hold values.
        conductivity_unit
            Unit of the conductivity. Default: the unit of the class tables, and
            'mm/h' for a raster of values.
        """
        if isinstance(reclassify, str):
            reclassify = get_soil_class_tables(reclassify)
        if isinstance(reclassify, SoilClassTables):
            if conductivity_unit is None:
                conductivity_unit = reclassify.conductivity_unit
            tables = {
                "available_water_content": reclassify.available_water_content,
                "soil_depth": reclassify.soil_depth,
                "conductivity": reclassify.conductivity,
            }
        else:
            tables = reclassify or {}

        properties = [
            ("available_water_content", available_water_content, "awc", "%"),
            ("soil_depth", soil_depth, "soil_depth", "m"),
            ("conductivity", conductivity, "conductivity", conductivity_unit or "mm/h"),
        ]
        for key, path, name, unit in properties:
            if path is None:
                continue
            self.extract_unit_property_from_raster(
                path, name, unit, reclassify=tables.get(key)
            )

    def get_hydro_unit_count(self) -> int:
        """
        Get the number of hydro units.

        Returns
        -------
        The number of hydro units.
        """
        if self.hydro_units is None:
            raise DataError(
                "No hydro units to count.",
                data_type="hydro units",
                reason="Not initialized",
            )

        return self.hydro_units.get_hydro_unit_count()

    def get_hydro_units_elevations(self) -> np.ndarray:
        """
        Get the elevation of the hydro units.

        Returns
        -------
        The elevation of the hydro units.
        """
        if self.hydro_units is None:
            raise DataError(
                "No hydro units to count.",
                data_type="hydro units",
                reason="Not initialized",
            )

        return self.hydro_units.get("elevation")

    def get_hydro_units_attributes(self) -> HydroUnits:
        """
        Extract the hydro units attributes.

        Returns
        -------
        The hydro units attributes.
        """
        if not HAS_PYPROJ:
            raise ImportError("pyproj is required to do this.")

        if self.topography.slope is None or self.topography.aspect is None:
            self.topography.calculate_slope_aspect()

        if not self.hydro_units.has("id"):
            unit_ids = np.unique(self.map_unit_ids)
            unit_ids = unit_ids[unit_ids != 0]
            self.hydro_units.add_property("id", unit_ids, "-", set_first=True)
        else:
            unit_ids = self.hydro_units.get("id").tolist()

        # Hydro units created after the subbasins (e.g. from a unit raster) get their
        # subbasin; the discretization sets it itself.
        if self.map_subbasin_ids is not None and not self.hydro_units.has(
            self.hydro_units.SUBBASIN_COLUMN
        ):
            self.network.assign_hydro_units()

        res_area = []
        res_elevation = []
        res_elevation_mean = []
        res_elevation_min = []
        res_elevation_max = []
        res_slope = []
        res_aspect = []

        # The cells of each unit, as (rows, cols) indices: they select the same
        # values, in the same order, as a boolean mask of the unit would.
        cells, starts, ends = self._group_cells_by_unit(unit_ids)
        shape = self.map_unit_ids.shape

        for start, end in zip(starts, ends):
            mask_unit = np.unravel_index(cells[start:end], shape)

            # Compute the area of the unit
            n_cells = int(end - start)
            res_area.append(round(n_cells * self.dem.res[0] * self.dem.res[1], 2))

            # Compute the mean elevation of the unit
            res_elevation_mean.append(
                self.topography.extract_unit_mean_elevation(mask_unit)
            )
            if not self.hydro_units.has("elevation"):
                res_elevation.append(
                    self.topography.extract_unit_mean_elevation(mask_unit)
                )
                res_elevation_min.append(
                    self.topography.extract_unit_min_elevation(mask_unit)
                )
                res_elevation_max.append(
                    self.topography.extract_unit_max_elevation(mask_unit)
                )

            # Compute the slope and aspect of the unit
            res_slope.append(self.topography.extract_unit_mean_slope(mask_unit))
            res_aspect.append(self.topography.extract_unit_mean_aspect(mask_unit))

        # Calculate the mean unit coordinates in lat/lon
        res_lat, res_lon = self._extract_units_mean_lat_lon(unit_ids)

        if not self.hydro_units.has("elevation"):
            self.hydro_units.add_property("elevation", res_elevation, "m")
            self.hydro_units.add_property("elevation_min", res_elevation_min, "m")
            self.hydro_units.add_property("elevation_max", res_elevation_max, "m")

        self.hydro_units.add_property("elevation_mean", res_elevation_mean, "m")
        self.hydro_units.add_property("area", res_area, "m2")
        self.hydro_units.add_property("slope", res_slope, "deg")
        self.hydro_units.add_property("aspect", res_aspect, "deg")
        self.hydro_units.add_property("latitude", res_lat, "deg")
        self.hydro_units.add_property("longitude", res_lon, "deg")

        self.hydro_units.check_land_cover_fractions_not_empty()

        self.area = sum(res_area)

        return self.hydro_units

    def save_hydro_units_to_csv(self, path: str | Path) -> None:
        """
        Save the hydro units to a csv file.

        Parameters
        ----------
        path
            Path to the output file.
        """
        if self.hydro_units is None:
            raise DataError(
                "No hydro units to save.",
                data_type="hydro units",
                reason="Not initialized",
            )

        self.hydro_units.save_to_csv(path)

    def load_hydro_units_from_csv(self, path: str | Path) -> None:
        """
        Load hydro units from a csv file.

        Parameters
        ----------
        path
            Path to the csv file.
        """
        if not HAS_GEOPANDAS:
            raise ImportError("geopandas is required to do this.")

        self.hydro_units.load_from_csv(path)

    def save_unit_ids_raster(
        self, output_path: str | Path, output_filename: str = "unit_ids.tif"
    ) -> None:
        """
        Save the unit ids raster to a file.

        Parameters
        ----------
        output_path
            Path to the output file.
        output_filename
            Name of the output file. Default is 'unit_ids.tif'.
        """
        if self.map_unit_ids is None:
            raise DataError(
                "No unit ids raster to save.",
                data_type="unit ids raster",
                reason="Not initialized",
            )

        full_path = Path(output_path) / output_filename

        # Create the profile
        profile = self.dem.profile
        profile.update(dtype=rasterio.uint16, count=1, compress="lzw", nodata=0)

        with rasterio.open(full_path, "w", **profile) as dst:
            dst.write(self.map_unit_ids, 1)

    def load_unit_ids_from_raster(
        self, path: str, filename: str = "unit_ids.tif"
    ) -> None:
        """
        Load hydro units from a raster file.

        Parameters
        ----------
        path
            Path to the directory containing the raster file. If the path is a file,
            it will be used as the full path.
        filename
            Name of the raster file. Default is 'unit_ids.tif'.
        """
        if not HAS_RASTERIO:
            raise ImportError("rasterio is required to do this.")

        # If path is a file, use it directly
        if Path(path).is_file():
            full_path = Path(path)
        else:
            full_path = Path(path) / filename

        with rasterio.open(full_path) as src:
            self._check_crs(src)
            if self.outline is not None:
                geoms = [mapping(polygon) for polygon in self.outline]
                self.map_unit_ids, _ = mask(src, geoms, crop=False)
            else:
                self.map_unit_ids = src.read(1)
            self.map_unit_ids[self.map_unit_ids == src.nodata] = 0

            if len(self.map_unit_ids.shape) == 3:
                self.map_unit_ids = self.map_unit_ids[0]

            self.map_unit_ids = self.map_unit_ids.astype(rasterio.uint16)

    def get_dem_x_resolution(self) -> float:
        """
        Get the DEM x resolution.

        Returns
        -------
        The DEM x resolution.
        """
        return abs(self.dem.transform[0])

    def get_dem_y_resolution(self) -> float:
        """
        Get the DEM y resolution.

        Returns
        -------
        The DEM y resolution.
        """
        return abs(self.dem.transform[4])

    def get_attribute_raster_x_resolution(self, attr_name: str = "dem") -> float:
        """
        Get the given attribute raster x resolution.

        Parameters
        ----------
        attr_name
            Name of the attribute.

        Returns
        -------
        The attribute raster x resolution.
        """
        if attr_name not in self.attributes.keys():
            raise DataError(
                f"Attribute raster {attr_name} not found.",
                data_type="attribute raster",
                reason="Not loaded",
            )

        return abs(self.attributes[attr_name].src.transform[0])

    def get_attribute_raster_y_resolution(self, attr_name: str = "dem") -> float:
        """
        Get the given attribute raster y resolution.

        Parameters
        ----------
        attr_name
            Name of the attribute.

        Returns
        -------
        The attribute raster y resolution.
        """
        if attr_name not in self.attributes.keys():
            raise DataError(
                f"Attribute raster {attr_name} not found.",
                data_type="attribute raster",
                reason="Not loaded",
            )

        return abs(self.attributes[attr_name].src.transform[4])

    def get_dem_pixel_area(self) -> float:
        """
        Get the DEM pixel area.

        Returns
        -------
        The DEM pixel area.
        """
        return self.get_dem_x_resolution() * self.get_dem_y_resolution()

    def get_dem_mean_lat_lon(self) -> tuple[float, float]:
        """
        Get the mean latitude and longitude of the DEM extent.

        Calculates the central coordinates of the catchment DEM and converts them
        from the catchment CRS to latitude/longitude (EPSG:4326).

        Returns
        -------
        tuple[float, float]
            Tuple of (mean_latitude, mean_longitude) in degrees.
        """
        # Central coordinates of the catchment
        mean_x = self.dem.bounds[0] + (self.dem.bounds[2] - self.dem.bounds[0]) / 2
        if self.dem.bounds[3] > self.dem.bounds[1]:
            mean_y = self.dem.bounds[1] + (self.dem.bounds[3] - self.dem.bounds[1]) / 2
        else:
            mean_y = self.dem.bounds[3] + (self.dem.bounds[1] - self.dem.bounds[3]) / 2

        # Get the mean coordinates of the unit in lat/lon
        transformer = pyproj.Transformer.from_crs(self.crs, 4326, always_xy=True)
        mean_lon, mean_lat = transformer.transform(mean_x, mean_y)

        return mean_lat, mean_lon

    def create_dem_pixel_geometry(self, i: int, j: int) -> shapely.geometry.Polygon:
        """
        Create a shapely geometry of the DEM pixel.

        Parameters
        ----------
        i
            The row of the pixel.
        j
            The column of the pixel.

        Returns
        -------
        The shapely geometry of the pixel.
        """
        if not HAS_SHAPELY:
            raise ImportError("shapely is required to do this.")

        xy = self.dem.xy(i, j)
        x_size = self.get_dem_x_resolution()
        y_size = self.get_dem_y_resolution()
        x_min = xy[0] - x_size / 2
        y_min = xy[1] - y_size / 2
        x_max = xy[0] + x_size / 2
        y_max = xy[1] + y_size / 2

        return shapely.geometry.box(x_min, y_min, x_max, y_max)

    def mask_dem(
        self,
        shapefile: gpd.GeoDataFrame,
        nodata: float = -9999,
        all_touched: bool = True,
    ) -> np.ndarray:
        """
        Rasterize vector geometries onto the DEM grid.

        Masks the catchment DEM with the geometries of ``shapefile`` (which must be in
        the catchment CRS): cells covered by a geometry keep their DEM value, cells
        outside get ``nodata``. Used to derive per-cell presence masks from polygons
        (e.g. land cover, glacier extent, sub-catchments).

        Parameters
        ----------
        shapefile
            GeoDataFrame of geometries, expressed in the catchment CRS.
        nodata
            Value assigned to cells outside the geometries. Default: -9999.
        all_touched
            If True (default), every cell touched by a geometry is included; if False,
            only cells whose centre falls within a geometry.

        Returns
        -------
        np.ndarray
            2D array over the DEM grid holding the DEM value where a geometry is present
            and ``nodata`` elsewhere.
        """
        if not HAS_RASTERIO:
            raise ImportError("rasterio is required to do this.")
        if not HAS_SHAPELY:
            raise ImportError("shapely is required to do this.")

        geoms = [mapping(geo) for geo in shapefile.geometry.values]
        dem_masked, _ = mask(self.dem, geoms, crop=False, all_touched=all_touched)
        dem_masked[dem_masked == self.dem.nodata] = nodata
        if len(dem_masked.shape) == 3:
            dem_masked = dem_masked[0]

        return dem_masked

    def initialize_area_from_land_cover_change(
        self, land_cover_name: str, land_cover_change: pd.DataFrame
    ) -> None:
        """
        Initialize the HydroUnits cover area from a land cover change object.

        Must be called before ``Model.setup()``: it updates the land cover fractions
        that the model reads at build time. Calling it afterwards changes the hydro
        units' settings but does not propagate to an already-built model.

        Parameters
        ----------
        land_cover_name
            The name of the land cover to initialize.
        land_cover_change
            The land cover change dataframe.
        """
        if self.map_unit_ids is None:
            raise DataError(
                "No hydro units to initialize.",
                data_type="hydro units",
                reason="Not initialized",
            )

        if land_cover_name in ("open", "ground", "generic", "generic_land_cover"):
            raise ConfigurationError(
                f"You should not initialize the generic soil ('{land_cover_name}') "
                f"land cover type; it absorbs the residual area automatically.",
                item_name="land_cover_name",
                item_value=land_cover_name,
                reason="Invalid land cover type",
            )

        self.hydro_units.initialize_from_land_cover_change(
            land_cover_name, land_cover_change
        )

    def initialize_land_cover_fractions(self) -> None:
        """
        Initialize land cover fractions for all hydro units.

        Sets up the initial fractional areas for each land cover type within
        each hydro unit based on the available land cover data.
        """
        self.hydro_units.initialize_land_cover_fractions()

    def extract_land_cover_from_raster(self, *args, **kwargs) -> None:
        """
        Extract land-cover fractions from a categorical raster (e.g. ESA WorldCover).

        Call the ``extract_from_raster`` method of the CatchmentLandCover class.
        """
        self.land_cover.extract_from_raster(*args, **kwargs)

    def extract_land_cover_from_shapefile(self, *args, **kwargs) -> None:
        """
        Extract land-cover fractions from a vector dataset (e.g. swissTLMRegio).

        Call the ``extract_from_shapefile`` method of the CatchmentLandCover class.
        """
        self.land_cover.extract_from_shapefile(*args, **kwargs)

    def discretize_by(self, *args, **kwargs) -> None:
        """
        Call the discretize_by method of the Discretization class.

        Hydro units can span spatially distant areas; pass
        ``split_discontinuous=True`` to create one hydro unit per connected patch.
        """
        self.discretization.discretize_by(*args, **kwargs)

    def create_elevation_bands(self, *args, **kwargs) -> None:
        """
        Call the create_elevation_bands method of the Discretization class.

        Hydro units can span spatially distant areas; pass
        ``split_discontinuous=True`` to create one hydro unit per connected patch.
        """
        self.discretization.create_elevation_bands(*args, **kwargs)

    def get_mean_elevation(self) -> float:
        """
        Call the get_mean_elevation method of the Topography class.
        """
        return self.topography.get_mean_elevation()

    def resample_dem_and_calculate_slope_aspect(
        self, *args, **kwargs
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """
        Call the resample_dem_and_calculate_slope_aspect method of the Topography class.
        """
        return self.topography.resample_dem_and_calculate_slope_aspect(*args, **kwargs)

    def calculate_slope_aspect(self) -> None:
        """
        Call the calculate_slope_aspect method of the Topography class.
        """
        self.topography.calculate_slope_aspect()

    def get_hillshade(self, *args, **kwargs) -> np.ndarray:
        """
        Call the get_hillshade method of the Topography class.
        """
        return self.topography.get_hillshade(*args, **kwargs)

    def calculate_connectivity(self, *args, **kwargs) -> pd.DataFrame:
        """
        Call the calculate_connectivity method of the Connectivity class.
        """
        return self.connectivity.calculate(*args, **kwargs)

    def delineate_subbasins(self, *args, **kwargs) -> pd.DataFrame:
        """
        Delineate the subbasins of a river network from outlet points (gauges), or
        read them from subbasin polygons (local areas, nested drained areas, or both).

        See :meth:`CatchmentNetwork.delineate
        <hydrobricks.preprocessing.CatchmentNetwork.delineate>` for the parameters.
        The subbasin table is set on the hydro units (with their ``subbasin``
        column once they are created) and returned. The subbasins come first: the
        hydro units are then created within them, and delineating the subbasins of a
        catchment that already has hydro units is refused.
        """
        return self.network.delineate(*args, **kwargs)

    def save_subbasin_ids_raster(self, *args, **kwargs) -> None:
        """
        Save the subbasin ids raster (see
        :meth:`CatchmentNetwork.save_subbasin_ids_raster
        <hydrobricks.preprocessing.CatchmentNetwork.save_subbasin_ids_raster>`).
        """
        self.network.save_subbasin_ids_raster(*args, **kwargs)

    def calculate_daily_potential_radiation(self, *args, **kwargs) -> None:
        """
        Call the calculate_daily_potential_radiation method of the
        PotentialSolarRadiation class.
        """
        self.solar_radiation.calculate_daily_potential_radiation(*args, **kwargs)

    @staticmethod
    def calculate_cast_shadows(*args, **kwargs) -> np.ndarray:
        """
        Call the calculate_cast_shadows method of the PotentialSolarRadiation class.
        """
        from hydrobricks.preprocessing import PotentialSolarRadiation

        return PotentialSolarRadiation.calculate_cast_shadows(*args, **kwargs)

    def load_mean_annual_radiation_raster(self, *args, **kwargs) -> None:
        """
        Call the load_mean_annual_radiation_raster method of the
        PotentialSolarRadiation class.
        """
        self.solar_radiation.load_mean_annual_radiation_raster(*args, **kwargs)

    def upscale_and_save_mean_annual_radiation_rasters(self, *args, **kwargs) -> None:
        """
        Call the upscale_and_save_mean_annual_radiation_rasters method of the
        PotentialSolarRadiation class.
        """
        self.solar_radiation.upscale_and_save_mean_annual_radiation_rasters(
            *args, **kwargs
        )

    @staticmethod
    def get_solar_declination_rad(*args, **kwargs) -> float:
        """
        Call the get_solar_declination_rad method of the PotentialSolarRadiation class.
        """
        from hydrobricks.preprocessing import PotentialSolarRadiation

        return PotentialSolarRadiation.get_solar_declination_rad(*args, **kwargs)

    @staticmethod
    def get_solar_hour_angle_limit(*args, **kwargs) -> float | np.ndarray:
        """
        Call the get_solar_hour_angle_limit method of the PotentialSolarRadiation class.
        """
        from hydrobricks.preprocessing import PotentialSolarRadiation

        return PotentialSolarRadiation.get_solar_hour_angle_limit(*args, **kwargs)

    @staticmethod
    def get_solar_zenith(*args, **kwargs) -> float | np.ndarray:
        """
        Call the get_solar_zenith method of the PotentialSolarRadiation class.
        """
        from hydrobricks.preprocessing import PotentialSolarRadiation

        return PotentialSolarRadiation.get_solar_zenith(*args, **kwargs)

    @staticmethod
    def get_solar_azimuth_to_south(*args, **kwargs) -> np.ndarray:
        """
        Call the get_solar_azimuth_to_south method of the PotentialSolarRadiation class.
        """
        from hydrobricks.preprocessing import PotentialSolarRadiation

        return PotentialSolarRadiation.get_solar_azimuth_to_south(*args, **kwargs)

    @staticmethod
    def get_solar_azimuth_to_north(*args, **kwargs) -> float | np.ndarray:
        """
        Call the get_solar_azimuth_to_north method of the PotentialSolarRadiation class.
        """
        from hydrobricks.preprocessing import PotentialSolarRadiation

        return PotentialSolarRadiation.get_solar_azimuth_to_north(*args, **kwargs)

    def extract_unit_mean_lat_lon(self, mask_unit: np.ndarray) -> tuple[float, float]:
        """
        Extract the mean latitude and longitude for a hydro unit.

        Calculates the mean coordinates of pixels within a unit mask and converts
        them from the catchment CRS to latitude/longitude (EPSG:4326).

        Parameters
        ----------
        mask_unit
            Boolean mask array identifying the cells of the hydro unit.

        Returns
        -------
        tuple[float, float]
            Tuple of (mean_latitude, mean_longitude) in degrees.
        """
        # Get rows and cols of the unit
        rows, cols = np.where(mask_unit)

        # Get coordinates of the unit
        xs, ys = rasterio.transform.xy(self.dem.transform, list(rows), list(cols))

        # Get the mean coordinates of the unit
        mean_x = np.nanmean(xs)
        mean_y = np.nanmean(ys)

        # Get the mean coordinates of the unit in lat/lon
        transformer = pyproj.Transformer.from_crs(self.crs, 4326, always_xy=True)
        mean_lon, mean_lat = transformer.transform(mean_x, mean_y)

        return mean_lat, mean_lon

    def _extract_units_mean_lat_lon(
        self, unit_ids: list | np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """
        Extract the mean latitude and longitude of every hydro unit at once.

        Gives the same values as :meth:`extract_unit_mean_lat_lon` called per
        unit: each unit's cells are averaged in the same (row-major) order.

        Parameters
        ----------
        unit_ids
            The hydro unit ids.

        Returns
        -------
        tuple[np.ndarray, np.ndarray]
            The mean latitudes and longitudes in degrees, in the order of unit_ids.
        """
        cells, starts, ends = self._group_cells_by_unit(unit_ids)
        rows, cols = np.divmod(cells, self.map_unit_ids.shape[1])
        xs, ys = rasterio.transform.xy(self.dem.transform, rows, cols)
        xs = np.asarray(xs, dtype=np.float64)
        ys = np.asarray(ys, dtype=np.float64)

        mean_x = np.full(len(unit_ids), np.nan)
        mean_y = np.full(len(unit_ids), np.nan)
        for k, (start, end) in enumerate(zip(starts, ends)):
            if end > start:
                mean_x[k] = np.nanmean(xs[start:end].copy())
                mean_y[k] = np.nanmean(ys[start:end].copy())

        transformer = pyproj.Transformer.from_crs(self.crs, 4326, always_xy=True)
        mean_lon, mean_lat = transformer.transform(mean_x, mean_y)

        return np.asarray(mean_lat), np.asarray(mean_lon)

    def _group_cells_by_unit(
        self, unit_ids: list | np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        Group the cells of the unit map by hydro unit.

        Parameters
        ----------
        unit_ids
            The hydro unit ids.

        Returns
        -------
        tuple[np.ndarray, np.ndarray, np.ndarray]
            The flat indices of the cells of the units, grouped by unit and in
            row-major order within each unit, and for each unit of unit_ids the
            start and end of its cells in that array (equal for a unit without
            cells).
        """
        unit_ids = np.asarray(unit_ids)
        units = np.asarray(self.map_unit_ids).ravel()

        cells = np.flatnonzero(np.isin(units, unit_ids))
        cells = cells[np.argsort(units[cells], kind="stable")]
        sorted_units = units[cells]
        starts = np.searchsorted(sorted_units, unit_ids, side="left")
        ends = np.searchsorted(sorted_units, unit_ids, side="right")

        return cells, starts, ends

    def _extract_area(self, outline: str | Path | None) -> None:
        """
        Extract and compute the catchment area from outline shapefile.

        Parameters
        ----------
        outline
            Path to shapefile containing catchment outline.
            If None, area is not computed.
        """
        # The outline has to be given in meters.
        if not outline:
            return
        shapefile = gpd.read_file(outline)
        self._check_crs(shapefile)
        area = compute_area(shapefile)
        self.area = area

    def _extract_outline(self, outline: str | Path | None) -> None:
        """
        Extract catchment outline geometry from shapefile.

        Reads the shapefile, validates CRS, and stores the polygon geometries.

        Parameters
        ----------
        outline
            Path to shapefile containing catchment outline.
            If None, outline is not extracted.
        """
        if not outline:
            return
        shapefile = gpd.read_file(outline)
        self._check_crs(shapefile)
        geoms = shapefile.geometry.values
        self.outline = geoms

    def _extract_raster(
        self,
        raster_path: str | Path,
        reproject_crs: bool = False,
        crop: bool = False,
        margin: float = 1000.0,
        snap: float | None = 1000.0,
    ) -> tuple[rasterio.DatasetReader, np.ndarray]:
        """
        Extract raster data for the catchment.

        Reads a raster file, applies catchment outline masking if available, and
        replaces nodata values with NaN. By default the raster CRS must match the
        catchment CRS (no coordinate change is performed here). When ``reproject_crs``
        is True, the CRS check and the outline masking are skipped so the caller can
        warp the raster onto the DEM grid afterwards (the outline is expressed in the
        catchment/DEM CRS and cannot mask a raster in a different CRS).

        Parameters
        ----------
        raster_path
            Path of the raster file.
        reproject_crs
            If True, do not check the CRS nor mask by the outline (the caller
            reprojects the data onto the DEM grid). Default: False
        crop
            If True, only read the window covering the outline plus a margin
            (see :meth:`extract_dem`). Default: False
        margin, snap
            Margin kept around the outline and rounding of the cropped extent,
            in the units of the CRS. Only used when ``crop`` is True.

        Returns
        -------
        tuple[rasterio.DatasetReader, np.ndarray]
            Tuple containing:
            - src: The rasterio dataset reader object
            - masked_data: The masked raster data as numpy array

        Raises
        ------
        FileNotFoundError
            If the raster file does not exist.
        ImportError
            If rasterio or shapely is not installed.
        """
        if not Path(raster_path).is_file():
            raise DataError(
                f"File {raster_path} does not exist.",
                data_type="raster file",
                reason="File not found",
            )

        if not HAS_RASTERIO:
            raise ImportError("rasterio is required to do this.")
        if not HAS_SHAPELY:
            raise ImportError("shapely is required to do this.")

        src = rasterio.open(raster_path)

        if reproject_crs:
            # The CRS may differ from the catchment; the caller reprojects onto the
            # DEM grid. Read as float so nodata can be represented as NaN.
            masked_data = src.read(1).astype(float)
        else:
            self._check_crs(src)
            if crop and self.outline is not None:
                src = self._crop_raster_to_outline(src, margin, snap)
            if self.outline is not None:
                geoms = [mapping(polygon) for polygon in self.outline]
                masked_data, _ = mask(src, geoms, crop=False)
            else:
                masked_data = src.read(1)

        masked_data[masked_data == src.nodata] = np.nan
        if len(masked_data.shape) == 3:
            masked_data = masked_data[0]

        return src, masked_data

    def _check_crs(self, data: rasterio.DatasetReader | gpd.GeoDataFrame) -> None:
        """
        Check and validate CRS consistency with the catchment.

        Sets the catchment CRS if not already set, or verifies that the data CRS
        matches the catchment CRS.

        Parameters
        ----------
        data
            Rasterio dataset or GeoDataFrame to check CRS against.

        Raises
        ------
        ValueError
            If data CRS doesn't match the catchment CRS.
        """
        data_crs = self._get_crs_from_file(data)
        if self.crs is None:
            self.crs = data_crs
        else:
            if self.crs != data_crs:
                raise DataError(
                    "The CRS of the data does not match the CRS of the catchment.",
                    data_type="CRS",
                    reason="CRS mismatch",
                )

    @staticmethod
    def _get_crs_from_file(data: rasterio.DatasetReader | gpd.GeoDataFrame) -> str:
        """
        Extract CRS from a rasterio dataset or GeoDataFrame.

        Parameters
        ----------
        data
            Rasterio dataset or GeoDataFrame to extract CRS from.

        Returns
        -------
        str
            Coordinate Reference System identifier.

        Raises
        ------
        ValueError
            If data format is not recognized.
        """
        if isinstance(data, rasterio.DatasetReader):
            return data.crs
        elif isinstance(data, gpd.GeoDataFrame):
            return data.crs
        else:
            raise DataError(
                "Unknown data format.",
                data_type="data format",
                reason="Unsupported type",
            )
