from __future__ import annotations

import logging
import shutil
import warnings
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from hydrobricks import _hydrobricks, caching
from hydrobricks._constants import (
    AIR_MOLAR_MASS,
    ES_ECCENTRICITY,
    ES_SM_AXIS,
    GRAVITY,
    R_GAS,
    SEA_ATM_PRESSURE,
    SEA_HEIGHT,
    SEA_SURFACE_TEMPERATURE,
    SOLAR_CST,
    T_LAPSE_RATE,
    TO_DEG,
    TO_RAD,
)
from hydrobricks._exceptions import (
    ConfigurationError,
    DataError,
    DependencyError,
    ModelError,
)
from hydrobricks._optional import (
    HAS_NETCDF,
    HAS_RASTERIO,
    HAS_XARRAY,
    Dataset,
    rasterio,
    rxr,
    xr,
)
from hydrobricks.time_series import _available_cpus

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from hydrobricks.catchment import Catchment

if HAS_RASTERIO:
    from rasterio.enums import Resampling


class PotentialSolarRadiation:
    """
    A class to handle solar radiation data for a catchment area.
    """

    def __init__(self, catchment: Catchment) -> None:
        """
        Initialize the SolarRadiation class.

        Parameters
        ----------
        catchment
            The catchment object.
        """
        self.catchment: Catchment = catchment
        self.mean_annual_radiation: np.ndarray | None = None

    def calculate_daily_potential_radiation(
        self,
        output_path: str,
        resolution: float | None = None,
        atmos_transmissivity: float = 0.75,
        steps_per_hour: int = 4,
        with_cast_shadows: bool = True,
        cache_dir: str | Path | None = None,
        n_threads: int | None = None,
        implementation: str = "auto",
    ) -> None:
        """
        Compute the daily mean potential clear-sky direct solar radiation
        at the DEM surface [W/m²] using Hock (1999)'s equation.
        It is computed for each day of the year and saved in a netcdf file.

        Computes radiation accounting for terrain slope, aspect, latitude, and
        solar declination. Optionally includes cast shadows from surrounding terrain.

        Parameters
        ----------
        output_path
            Path to for created daily and annual mean potential clear-sky direct solar
            radiation files.
        resolution
            Desired pixel resolution, default is the DEM resolution.
        atmos_transmissivity
            Mean clear-sky atmospheric transmissivity, default is 0.75
            (value taken in Hock 1999)
        steps_per_hour
            Number of steps per hour to compute the potential radiation, default is 4.
        with_cast_shadows
            If True, the cast shadows are taken into account. Default is True.
        cache_dir
            Directory where the computed radiation files are cached, keyed by a
            hash of the DEM and options; an identical request copies them back
            into output_path instead of recomputing. Note that the cache holds
            an extra copy of the daily radiation netCDF file per key, which can
            be large. Default: None (caching disabled).
        n_threads
            Number of threads computing the days in parallel. Default: None (the
            CPUs available to the process). The result does not depend on it.
        implementation
            'cpp' for the compiled kernel, 'python' for the numpy implementation, or
            'auto' (default) for the compiled kernel when the compiled module offers
            it and the numpy implementation otherwise. Both compute the same terms:
            their results differ by rounding only (around 1e-13 W/m²).

        Notes
        -----
        This function is based on the R package TopoSol, authored by Matthew Olson.

        References
        ----------
        - Original R package: https://github.com/mattols/TopoSol
        - Hock, R. (1999). A distributed temperature-index ice-and snowmelt model
          including potential direct solar radiation. J. Glaciol., 45(149), 101-111.
        """
        # Cache lookup: copy previously computed radiation files back into
        # output_path for an identical request (same DEM, mask and options).
        payload_names = [
            "daily_potential_radiation.nc",
            "annual_potential_radiation.tif",
        ]
        payload_dir = None
        if cache_dir is not None:
            config = {
                "cache_version": 1,
                "resolution": resolution,
                "atmos_transmissivity": atmos_transmissivity,
                "steps_per_hour": steps_per_hour,
                "with_cast_shadows": with_cast_shadows,
                "dem_crs": str(self.catchment.dem.crs),
                "dem_shape": self.catchment.dem.shape,
                "dem_res": self.catchment.dem.res,
                # The DEM may be a window of the source raster (see
                # Catchment.extract_dem): the extent is part of the identity.
                "dem_bounds": tuple(self.catchment.dem.bounds),
                # The masked area (catchment outline) affects the results; its
                # mean elevation and latitude fingerprint it cheaply.
                "mean_elevation": float(self.catchment.topography.get_mean_elevation()),
                "mean_lat": float(
                    self.catchment.extract_unit_mean_lat_lon(self.catchment.dem_data)[0]
                ),
            }
            # The DEM gets a stat signature (not full bytes) as it can be large.
            # A cropped DEM is served from memory, so its source file is used.
            if self.catchment.dem_path is not None:
                dem_files = [str(self.catchment.dem_path)]
            else:
                dem_files = [
                    f for f in self.catchment.dem.files if not f.endswith(".aux.xml")
                ]
            key = caching.cache_key(config, caching.source_signature(dem_files))
            payload_dir = caching.cache_payload_dir(
                cache_dir, "potential_radiation", key
            )
            if caching.payload_complete(payload_dir, payload_names):
                logger.info(f"Loading cached potential radiation from {payload_dir}")
                Path(output_path).mkdir(parents=True, exist_ok=True)
                for name in payload_names:
                    shutil.copy2(payload_dir / name, Path(output_path) / name)
                self.load_mean_annual_radiation_raster(output_path)
                return

        # Resample the DEM and calculate the slope and aspect
        dem, masked_dem_data, slope, aspect = (
            self.catchment.topography.resample_dem_and_calculate_slope_aspect(
                resolution, output_path
            )
        )
        n_rows = slope.shape[0]
        n_cols = slope.shape[1]

        # Create an array with the day of the year (Julian Day)
        day_of_year = np.arange(1, 367)

        # Get some catchment attributes
        mean_elevation = self.catchment.topography.get_mean_elevation()
        mean_lat, _ = self.catchment.extract_unit_mean_lat_lon(self.catchment.dem_data)
        lat_rad = mean_lat * TO_RAD

        # Compute the solar declination
        solar_declin = self.get_solar_declination_rad(day_of_year)

        # Compute the hour angle starting value
        ha_limit = self.get_solar_hour_angle_limit(solar_declin, lat_rad)

        # Time intervals (360°/24h = 15° per hour, divided by the # of steps / hour)
        time_interval = (15 / steps_per_hour) * TO_RAD

        # Terms that do not change with the sun position, computed once.
        incidence_terms = self._incidence_terms(slope, aspect)
        if with_cast_shadows:
            dem_array, pixel_size = self._dem_array_and_pixel_size(dem)

        def day_sun_positions(i: int) -> tuple[np.ndarray, np.ndarray]:
            # List of hour angles throughout the day.
            ha_list = np.arange(
                -ha_limit[i], ha_limit[i] + time_interval, time_interval
            )

            # Compute the zenith and azimuth
            zenith = self.get_solar_zenith(ha_list, lat_rad, solar_declin[i])
            azimuth = self.get_solar_azimuth_to_south(ha_list, lat_rad, solar_declin[i])
            return zenith, azimuth

        if n_threads is None:
            n_threads = _available_cpus()
        n_threads = max(1, min(int(n_threads), len(day_of_year)))

        if self._use_compiled_kernel(implementation):
            daily_radiation = self._compiled_daily_radiation(
                day_sun_positions,
                day_of_year,
                dem,
                masked_dem_data,
                incidence_terms,
                mean_elevation,
                atmos_transmissivity,
                steps_per_hour,
                with_cast_shadows,
                n_threads,
            )
        else:
            # Only the numpy path fills a preallocated array (the compiled
            # kernel returns its own): allocating it for both doubled the peak
            # memory, days x cells x 8 bytes, of large catchments.
            daily_radiation = np.full((len(day_of_year), n_rows, n_cols), np.nan)
            # Index grids computed once to avoid repeated allocation.
            xv, yv = np.indices(dem.read(1).shape, dtype=np.int32)
            self._numpy_daily_radiation(
                daily_radiation,
                day_sun_positions,
                day_of_year,
                dem_array if with_cast_shadows else None,
                pixel_size if with_cast_shadows else None,
                masked_dem_data,
                incidence_terms,
                mean_elevation,
                atmos_transmissivity,
                steps_per_hour,
                with_cast_shadows,
                n_threads,
                xv,
                yv,
            )

        # Mean annual potential radiation

        mean_annual_radiation = self._nanmean_over_days(daily_radiation)
        self.upscale_and_save_mean_annual_radiation_rasters(
            mean_annual_radiation, dem, output_path
        )

        # Put the mask back on (we need the surrounding topography in the steps before)
        # And make sure the padding lines are also set to nans and not 0
        mean_annual_radiation[np.isnan(masked_dem_data)] = np.nan
        mean_annual_radiation[0, :] = np.nan
        mean_annual_radiation[-1, :] = np.nan
        mean_annual_radiation[:, 0] = np.nan
        mean_annual_radiation[:, -1] = np.nan

        # Save the daily potential radiation to a netcdf file
        self._save_potential_radiation_netcdf(
            daily_radiation, dem, masked_dem_data, day_of_year, output_path
        )

        # If DEM is the downsampled one, close it
        if dem.res[0] != self.catchment.get_dem_x_resolution():
            dem.close()

        # Save the produced files to the cache (the downsampled-DEM
        # intermediates are not part of the payload).
        if payload_dir is not None:
            payload_dir.mkdir(parents=True, exist_ok=True)
            for name in payload_names:
                shutil.copy2(Path(output_path) / name, payload_dir / name)
            logger.info(f"Saved potential radiation cache to {payload_dir}")

    @staticmethod
    def _nanmean_over_days(daily_radiation: np.ndarray) -> np.ndarray:
        """
        The mean over the days (first axis), ignoring NaNs, day by day.

        Same result as ``np.nanmean(daily_radiation, axis=0)`` (NaN where every
        day is NaN, without the warning), but without its full-size temporary
        copy of the array.
        """
        total = np.zeros(daily_radiation.shape[1:])
        count = np.zeros(daily_radiation.shape[1:], dtype=np.int32)
        for day in daily_radiation:
            valid = ~np.isnan(day)
            total[valid] += day[valid]
            count += valid
        mean = np.full(total.shape, np.nan)
        np.divide(total, count, out=mean, where=count > 0)
        return mean

    @staticmethod
    def _use_compiled_kernel(implementation: str) -> bool:
        """
        Whether to compute the radiation with the compiled kernel.
        """
        if implementation not in ("auto", "cpp", "python"):
            raise ConfigurationError(
                f"Unknown implementation: {implementation}.",
                item_name="implementation",
                item_value=implementation,
                reason="Expected 'auto', 'cpp' or 'python'",
            )
        if implementation == "python":
            return False
        available = hasattr(_hydrobricks, "compute_daily_potential_radiation_sums")
        if implementation == "cpp" and not available:
            raise ConfigurationError(
                "The compiled module has no potential radiation kernel: rebuild "
                "hydrobricks, or use implementation='python'.",
                item_name="implementation",
                item_value=implementation,
                reason="Compiled kernel not available",
            )
        if not available:
            logger.info(
                "The compiled module has no potential radiation kernel: using the "
                "Python implementation."
            )
        return available

    def _compiled_daily_radiation(
        self,
        day_sun_positions: Callable[[int], tuple[np.ndarray, np.ndarray]],
        day_of_year: np.ndarray,
        dem: rasterio.Dataset,
        masked_dem_data: np.ndarray,
        incidence_terms: tuple[np.ndarray, np.ndarray, np.ndarray],
        mean_elevation: float,
        atmos_transmissivity: float,
        steps_per_hour: int,
        with_cast_shadows: bool,
        n_threads: int,
    ) -> np.ndarray:
        """
        The daily potential radiation computed by the compiled kernel.

        The scalar terms of each sun position are computed here, with the same
        expressions as the numpy implementation; the kernel does the per-cell work.
        The kernel expands cos(azimuth - aspect) instead of computing a cosine per
        cell: its values differ from the numpy ones by rounding (around 1e-13 W/m²).
        """
        if with_cast_shadows:
            dem_array, pixel_size = self._dem_array_and_pixel_size(dem)
        else:
            dem_array, pixel_size = dem.read(1), abs(dem.res[0])

        positions = []
        day_offsets = [0]
        for i in range(len(day_of_year)):
            zenith, azimuth = day_sun_positions(i)
            for j in range(len(zenith)):
                # No irradiation with the sun below the horizon (the Hock equation
                # gives 0 from 90° - 1e-10 on).
                if zenith[j] > 90 - 1e-10:
                    continue
                zenith_rad = zenith[j] * TO_RAD
                octant, angle = self._shadow_ray_geometry(azimuth[j])
                positions.append(
                    (
                        np.cos(zenith_rad),
                        np.sin(zenith_rad),
                        azimuth[j] * TO_RAD,
                        self._hock_radiation_factor(
                            mean_elevation,
                            atmos_transmissivity,
                            day_of_year[i],
                            zenith[j],
                        ),
                        np.tan(zenith[j] * TO_RAD),
                        angle,
                        octant,
                    )
                )
            day_offsets.append(len(positions))

        # The kernel releases the GIL and computes the days in parallel threads.
        cos_slope, sin_slope, aspect_rad = incidence_terms
        daily_radiation, max_excess = (
            _hydrobricks.compute_daily_potential_radiation_sums(
                dem_array,
                masked_dem_data,
                cos_slope,
                sin_slope,
                aspect_rad,
                float(pixel_size),
                np.asarray(positions, dtype=float).reshape(-1, 7),
                np.asarray(day_offsets, dtype=np.int32),
                with_cast_shadows,
                n_threads,
            )
        )

        if not max_excess < 10 ** (-6):
            raise ConfigurationError(
                "Argument of arccos is above or below 1.",
                item_name="cosine_term",
                item_value=max_excess + 1,
                reason="Value outside [-1, 1] range",
            )
        daily_radiation /= 24 * steps_per_hour
        return daily_radiation

    def _numpy_daily_radiation(
        self,
        daily_radiation: np.ndarray,
        day_sun_positions: Callable[[int], tuple[np.ndarray, np.ndarray]],
        day_of_year: np.ndarray,
        dem_array: np.ndarray | None,
        pixel_size: float | None,
        masked_dem_data: np.ndarray,
        incidence_terms: tuple[np.ndarray, np.ndarray, np.ndarray],
        mean_elevation: float,
        atmos_transmissivity: float,
        steps_per_hour: int,
        with_cast_shadows: bool,
        n_threads: int,
        xv: np.ndarray,
        yv: np.ndarray,
    ) -> None:
        """
        Fill the daily potential radiation with the numpy implementation (the
        fallback of the compiled kernel).
        """
        n_rows, n_cols = daily_radiation.shape[1:]

        def compute_day(i: int) -> None:
            # Print every 10 days
            if day_of_year[i] % 10 == 0:
                logger.debug(f"Computing radiation for day {day_of_year[i]}")

            zenith, azimuth = day_sun_positions(i)

            # Sum of the potential radiation over the time intervals (a missing
            # value counts as 0, as in a nansum).
            day_sum = np.zeros((n_rows, n_cols))
            for j in range(len(zenith)):
                # Shorten computation time, because if zenith >= 90 : no irradiation.
                if zenith[j] >= 90:
                    continue

                cos_incidence = self._cos_incidence_from_terms(
                    zenith[j], azimuth[j], incidence_terms
                )
                potential_radiation = self._calculate_radiation_hock_equation(
                    mean_elevation,
                    atmos_transmissivity,
                    day_of_year[i],
                    zenith[j],
                    cos_incidence,
                )

                # Account for cast shadows
                if with_cast_shadows:
                    cast_shadows = self._cast_shadows(
                        dem_array,
                        pixel_size,
                        masked_dem_data,
                        zenith[j],
                        azimuth[j],
                        xv,
                        yv,
                    )
                    potential_radiation = potential_radiation * (1 - cast_shadows)

                day_sum += np.where(
                    np.isnan(potential_radiation), 0.0, potential_radiation
                )

            daily_radiation[i, :, :] = day_sum
            daily_radiation[i, :, :] /= 24 * steps_per_hour

        # The days are independent, and numpy releases the GIL on whole-grid
        # operations: they are computed in parallel threads. Each day keeps the
        # same operations in the same order, so the result does not depend on the
        # number of threads.
        with ThreadPoolExecutor(
            max_workers=n_threads, thread_name_prefix="hydrobricks-radiation"
        ) as executor:
            # Consuming the results raises the exception of a failed day.
            list(executor.map(compute_day, range(len(day_of_year))))

    def load_mean_annual_radiation_raster(
        self, dir_path: str, filename: str = "annual_potential_radiation.tif"
    ) -> None:
        """
        Load the mean annual radiation raster.

        Loads a pre-computed mean annual radiation raster from a file and stores it
        in the mean_annual_radiation attribute.

        Parameters
        ----------
        dir_path
            Path to the input file directory.
        filename
            Name of the input file. Default is 'annual_potential_radiation.tif'.
        """
        with rxr.open_rasterio(Path(dir_path) / filename) as _raw:
            self.mean_annual_radiation = _raw.drop_vars("band")[0].load()

    def upscale_and_save_mean_annual_radiation_rasters(
        self,
        mean_annual_radiation: np.ndarray,
        dem: rasterio.Dataset,
        output_path: str,
        output_filename: str = "annual_potential_radiation.tif",
    ) -> None:
        """
        Save the mean annual radiation rasters (downsampled and at DEM resolution)
        to a file.

        Upscales radiation from a coarser resolution to the DEM resolution using
        bilinear interpolation if necessary, and saves both the intermediate
        downsampled raster and the final raster at DEM resolution.

        Parameters
        ----------
        mean_annual_radiation
            Downsampled mean annual radiation.
        dem
            The DEM at the resolution of the radiation.
        output_path
            Path to the output directory.
        output_filename
            Name of the output file. Default is 'annual_potential_radiation.tif'.
        """
        # Create the profile
        profile = dem.profile

        # Define the output paths
        temp_path = Path(output_path) / "downsampled_annual_potential_radiation.tif"
        res_path = Path(output_path) / output_filename

        # If both resolutions are the same, just save the mean annual radiation
        if dem.res[0] == self.catchment.get_dem_x_resolution():
            with rasterio.open(res_path, "w", **profile) as dst:
                dst.write(mean_annual_radiation, 1)
            self.mean_annual_radiation = mean_annual_radiation
            return

        # Save a temporary file to upscale the mean annual radiation
        with rasterio.open(temp_path, "w", **profile) as dst:
            dst.write(mean_annual_radiation, 1)

        # Upscale the mean annual radiation to the DEM resolution
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=UserWarning)  # pyproj
            # Bind the context manager to the opened dataset rather than to a derived
            # slice of it: closing the slice does not reliably release the file handle.
            # A later call rewrites this intermediate, which Windows refuses while a
            # handle is still open (rasterio deletes before writing).
            with rxr.open_rasterio(temp_path) as _raw:
                xr_dem = _raw.drop_vars("band")[0]
                xr_dem_upscaled = xr_dem.rio.reproject(
                    xr_dem.rio.crs,
                    shape=self.catchment.dem.shape,
                    resampling=Resampling.bilinear,
                )
                xr_dem_upscaled.rio.to_raster(res_path)
                self.mean_annual_radiation = xr_dem_upscaled.to_numpy()

        xr_dem_upscaled.close()

    @staticmethod
    def calculate_cast_shadows(
        dem_dataset: rasterio.Dataset,
        masked_dem: np.ndarray,
        zenith: float,
        azimuth: float,
        xv: np.ndarray = None,
        yv: np.ndarray = None,
    ) -> np.ndarray:
        """
        Calculate the cast shadows on terrain from a given sun position.

        The approach relies on tilting the DEM to obtain a horizon matching the sun
        rays and filling the DEM. The algorithm is applied to the whole topography
        before masking the areas outside the catchment.

        Parameters
        ----------
        dem_dataset
            Opened rasterio DEM dataset.
        masked_dem
            DEM array masked for catchment extent.
        zenith
            Solar zenith angle in degrees.
        azimuth
            Solar azimuth angle in degrees from north.
        xv
            Pre-computed x grid for the DEM, to avoid repeated allocation.
            If None, it will be computed inside the function. Default is None.
        yv
            Pre-computed y grid for the DEM, to avoid repeated allocation.
            If None, it will be computed inside the function. Default is None.

        Returns
        -------
        np.ndarray
            Binary mask where 1 indicates shadowed areas and 0 indicates sunlit areas.

        Notes
        -----
        The algorithm is applied to the whole topography before masking the
        areas outside the catchment.
        """
        dem, pixel_size = PotentialSolarRadiation._dem_array_and_pixel_size(dem_dataset)
        return PotentialSolarRadiation._cast_shadows(
            dem, pixel_size, masked_dem, zenith, azimuth, xv, yv
        )

    @staticmethod
    def _shadow_ray_geometry(azimuth: float) -> tuple[int, float]:
        """
        The octant of the azimuth (0: NNE to 7: NNW) and the tangent of the angle of
        the solar rays to the grid in this octant, for the cast shadows.
        """
        if azimuth < -135:  # NNE
            return 0, np.tan(-(azimuth + 90) * TO_RAD)
        if azimuth < -90:  # ENE
            return 1, np.tan((azimuth + 180) * TO_RAD)
        if azimuth < -45:  # ESE
            return 2, np.tan(-azimuth * TO_RAD)
        if azimuth < 0:  # SSE
            return 3, np.tan((90 + azimuth) * TO_RAD)
        if azimuth < 45:  # SSW
            return 4, np.tan((90 - azimuth) * TO_RAD)
        if azimuth < 90:  # WSW
            return 5, np.tan(azimuth * TO_RAD)
        if azimuth < 135:  # WNW
            return 6, np.tan((180 - azimuth) * TO_RAD)
        return 7, np.tan((azimuth - 90) * TO_RAD)  # NNW

    @staticmethod
    def _dem_array_and_pixel_size(
        dem_dataset: rasterio.Dataset,
    ) -> tuple[np.ndarray, float]:
        """
        Read the DEM and its pixel size, which must be square for the cast shadows.
        """
        dem = dem_dataset.read(1)
        x_size = abs(dem_dataset.res[0])
        y_size = abs(dem_dataset.res[1])

        if x_size != y_size:
            raise DataError(
                "The DEM x and y resolutions must be equal "
                "for computing the cast shadows.",
                data_type="DEM",
                reason="Unequal x and y resolutions",
            )

        return dem, (x_size + y_size) / 2

    @staticmethod
    def _cast_shadows(
        dem: np.ndarray,
        pixel_size: float,
        masked_dem: np.ndarray,
        zenith: float,
        azimuth: float,
        xv: np.ndarray | None = None,
        yv: np.ndarray | None = None,
    ) -> np.ndarray:
        """
        The cast shadows of :meth:`calculate_cast_shadows`, from the DEM array (read
        once by the caller rather than at every sun position).
        """
        if zenith >= 90:
            cast_shadows = np.ones(dem.shape)
            cast_shadows[np.isnan(masked_dem)] = np.nan
            return cast_shadows

        # Get the x and y grids for the DEM
        if xv is None or yv is None:
            xv, yv = np.indices(dem.shape, dtype=np.int32)

        # Get the base arrays for the solar ray IDs and the offset distances
        octant, angle = PotentialSolarRadiation._shadow_ray_geometry(azimuth)
        ref_grid, base_ray_ids = (
            (xv, yv[:, ::-1]),  # NNE
            (yv[:, ::-1], xv),  # ENE
            (yv[:, ::-1], xv[::-1, :]),  # ESE
            (xv[::-1, :], yv[:, ::-1]),  # SSE
            (xv[::-1, :], yv),  # SSW
            (yv, xv[::-1, :]),  # WSW
            (yv, xv),  # WNW
            (xv, yv),  # NNW
        )[octant]

        # The arrays below are computed in place, on as few temporaries as possible
        # (this runs for every sun position); the arithmetic is unchanged.

        # Computation of the solar ray paths for each pixel (rays with different IDs).
        ray_ids = ref_grid / angle
        np.subtract(base_ray_ids, ray_ids, out=ray_ids)  # Offset (from azimuth)
        ray_ids -= np.min(ray_ids)  # Set all IDs to positive values
        ray_ids = ray_ids.astype(np.intp)  # Convert to int
        ray_ids += 1

        # Compute the tilted DEM
        tilted_dem = base_ray_ids / angle
        tilted_dem += ref_grid  # Projected (orthogonal) distance
        tilted_dem *= pixel_size
        tilted_dem /= np.tan(zenith * TO_RAD)  # Tilt heights
        np.add(dem, tilted_dem, out=tilted_dem)  # DEM tilted by the zenith angle

        # Remapping of the solar rays on another matrix to process them: the
        # tilted DEM is mapped from the solar rays to rows/columns (as flat
        # indices, for a faster scatter and gather).
        n_cols = int(np.max(ref_grid)) + 1
        flat_ids = ray_ids * n_cols
        flat_ids += ref_grid
        mapped = np.full((int(ray_ids.max()) + 1, n_cols), np.nan)
        mapped.ravel()[flat_ids] = tilted_dem
        accumulated = np.fmax.accumulate(mapped, axis=1)
        shadowed = accumulated > mapped
        cast_shadows = shadowed.ravel()[flat_ids].astype(float)

        # Put the mask back on (we previously needed the surrounding topography).
        cast_shadows[np.isnan(masked_dem)] = np.nan

        return cast_shadows

    @staticmethod
    def get_solar_declination_rad(day_of_year: int | np.ndarray) -> float:
        """
        Compute the solar declination.

        The solar declination is the angle between the rays of the Sun and the
        plane of the Earth's equator. It represents how much the sun is
        tilted towards or away from the observer's latitude. The calculation
        involves trigonometric functions to account for the observer's latitude
        and the position of the sun in the sky.

        Parameters
        ----------
        day_of_year
            Day of the year (1-366).

        Returns
        -------
        The solar declination in radians
        """

        # Normalized day of the year
        # '(jd-172)' calculates the number of days that have passed since the summer
        # solstice (around June 21st), which is day 172 in a non-leap year.
        # '(360*(jd-172))/365' normalizes this count to a value representing the
        # position in the orbit of the Earth around the Sun (in degrees).
        ndy = (360 * (day_of_year - 172)) / 365

        # The cos(...) function is applied to the normalized day of the year. It
        # produces values between -1 and 1, representing the variation in solar
        # declination throughout the year. The constant factor 23.45 represents the
        # tilt of the Earth's axis relative to its orbital plane. This tilt causes the
        # variation in the angle of the sun's rays reaching different latitudes
        # on Earth.
        solar_declin = 23.45 * np.cos(ndy * TO_RAD) * TO_RAD

        return solar_declin

    @staticmethod
    def get_solar_hour_angle_limit(
        solar_declination: float | np.ndarray,
        lat_rad: float,
    ) -> float | np.ndarray:
        """
        Compute the hour angle limit value (min/max).

        The hour angle is the angular distance between the sun and the observer's
        meridian. It is typically measured in degrees. The tangent of
        solar_declin/lat_rad represents the ratio of the opposite side
        (vertical component of the sun's rays) to the adjacent side (horizontal
        component). It helps capture how much the sun/the observer's location is
        tilted north or south relative to the equator.

        Parameters
        ----------
        solar_declination
            Solar declination in radians.
        lat_rad
            Latitude in radians.

        Returns
        -------
        The limit value of the hour angle in radians.
        """

        # The negative sign is applied because the Hour Angle is negative in the
        # morning and positive in the afternoon.
        hour_angle = np.arccos(-np.tan(solar_declination) * np.tan(lat_rad))

        return hour_angle

    @staticmethod
    def get_solar_zenith(
        hour_angles: float | np.ndarray, lat_rad: float, solar_declination: float
    ) -> float | np.ndarray:
        """
        Compute the solar zenith.

        The Solar zenith (IQBAL 2012) is the angle between the sun and the
        vertical (zenith) position directly above the observer. The result is
        expressed in degrees. The calculation involves trigonometric functions
        to account for the observer's latitude, the solar declination, and the
        position of the sun in the sky (represented by the Hour Angles).

        Parameters
        ----------
        hour_angles
            Hour angle(s).
        lat_rad
            Latitude in radians.
        solar_declination
            Solar declination in radians.

        Returns
        -------
        The solar zenith in degrees.
        """
        zenith = (
            np.arccos(
                (np.sin(lat_rad) * np.sin(solar_declination))
                + (np.cos(lat_rad) * np.cos(solar_declination) * np.cos(hour_angles))
            )
            * TO_DEG
        )
        return zenith

    @staticmethod
    def get_solar_azimuth_to_south(
        hour_angles: float | np.ndarray, lat_rad: float, solar_declination: float
    ) -> np.ndarray:
        """
        Compute the solar azimuth relative to the south.

        The solar azimuth is the angle between the sun and the observer's meridian.
        It is typically measured in degrees.
        Azimuth with negative values before solar noon and positive values with
        positive values after solar noon. Solar noon is defined by the change in sign
        of the hour angle (negative in the morning, positive in the afternoon).
        From https://www.astrolabe-science.fr/diagramme-solaire-azimut-hauteur

        Parameters
        ----------
        hour_angles
            Array with the hour angles.
        lat_rad
            Latitude in radians.
        solar_declination
            Solar declination.

        Returns
        -------
        The solar azimuth in degrees.
        """
        convert_to_float = False
        if isinstance(hour_angles, (int, float)):
            hour_angles = np.array([hour_angles])
            convert_to_float = True

        azimuth = np.degrees(
            np.arctan(
                np.sin(hour_angles)
                / (
                    np.sin(lat_rad) * np.cos(hour_angles)
                    - np.cos(lat_rad) * np.tan(solar_declination)
                )
            )
        )
        azimuth[np.where((azimuth < 0) & (hour_angles > 0))] += 180
        azimuth[np.where((azimuth > 0) & (hour_angles < 0))] -= 180

        if convert_to_float:
            azimuth = azimuth[0]

        return azimuth

    @staticmethod
    def get_solar_azimuth_to_north(
        hour_angles: float | np.ndarray, lat_rad: float, solar_declination: float
    ) -> float | np.ndarray:
        """
        Compute the solar azimuth relative to the north.
        See get_solar_azimuth_to_south() for more details.
        """
        azimuth = PotentialSolarRadiation.get_solar_azimuth_to_south(
            hour_angles, lat_rad, solar_declination
        )
        azimuth += 180

        return azimuth

    @staticmethod
    def _calculate_radiation_hock_equation(
        elevation: float,
        atmos_transmissivity: float,
        day_of_year: int | float,
        zenith: float,
        cos_incidence: np.array,
    ) -> np.array:
        """
        Hock (2005) equation to compute the potential clear-sky direct solar
        radiation at the ice or snow surface [W/m²].

        Parameters
        ----------
        elevation
            Height above sea level [m]
        atmos_transmissivity
            Mean clear-sky atmospheric transmissivity
        day_of_year
            Day of the year (Julian Day)
        zenith
            Solar zenith for one moment during the day (IQBAL 2012)
        incidence_angle
            Angle of incidence between the normal to the grid slope and the
            solar beam

        Returns
        -------
        The potential clear-sky direct solar radiation at the ice or snow
        surface [W/m²]

        Notes
        -----
        This function is based on the R package TopoSol, authored by Matthew Olson.

        References
        ----------
        - Original R package: https://github.com/mattols/TopoSol
        """

        # Hock equation (Hock, 1999) to compute the potential
        # clear-sky direct solar radiation
        if zenith > 90 - 1e-10:
            empty_matrix = np.zeros(cos_incidence.shape)
            # Set border values to nan
            empty_matrix[0, :] = np.nan
            empty_matrix[-1, :] = np.nan
            empty_matrix[:, 0] = np.nan
            empty_matrix[:, -1] = np.nan

            return empty_matrix

        return (
            PotentialSolarRadiation._hock_radiation_factor(
                elevation, atmos_transmissivity, day_of_year, zenith
            )
            * cos_incidence
        )

    @staticmethod
    def _hock_radiation_factor(
        elevation: float,
        atmos_transmissivity: float,
        day_of_year: int | float,
        zenith: float,
    ) -> float:
        """
        The potential clear-sky direct solar radiation on a surface normal to the
        sun rays [W/m²]: the Hock equation without the cosine of the incidence angle
        (see :meth:`_calculate_radiation_hock_equation`).
        """
        # True anomaly (the angle subtended at the Sun between the semi major
        # axis line and the current position). It sweeps ~360° over the year,
        # i.e. ~360/365.5 °/day. The ratio was previously inverted (365.5/360),
        # which made the angle advance ~1% too fast over the year.
        # Different definition here:
        # https://physics.stackexchange.com/questions/177949/earth-sun-distance-on-a-given-day-of-the-year
        theta = (360 / 365.5) * day_of_year

        # Current Sun-Earth distance (computed using the modern version of
        # Kepler's first law)
        current_se_dist = (ES_SM_AXIS * (1 - ES_ECCENTRICITY * ES_ECCENTRICITY)) / (
            1 + ES_ECCENTRICITY * np.cos(theta * TO_RAD)
        )

        # Atmospheric pressure
        local_pressure = SEA_ATM_PRESSURE * (
            1 + (T_LAPSE_RATE / SEA_SURFACE_TEMPERATURE) * (elevation - SEA_HEIGHT)
        ) ** ((-GRAVITY * AIR_MOLAR_MASS) / (R_GAS * T_LAPSE_RATE))

        return (
            SOLAR_CST
            * ((ES_SM_AXIS / current_se_dist) ** 2)
            * atmos_transmissivity
            ** (local_pressure / (SEA_ATM_PRESSURE * np.cos(zenith * TO_RAD)))
        )

    @staticmethod
    def _calculate_angle_of_incidence(
        zenith: float,
        slope: float,
        azimuth: float,
        aspect: float,
        tolerance: float = 10 ** (-6),
    ) -> np.ndarray:
        """
        Calculate the angle of incidence.

        Computes the angle between the solar ray direction and the normal to the
        terrain surface, accounting for both terrain slope and aspect relative to
        the sun's position.

        Parameters
        ----------
        zenith
            Solar zenith (IQBAL 2012), in degrees
        slope
            Slope of the DEM, in degrees
        azimuth
            Azimuth for ZSLOPE CALC, in degrees
        aspect
            Aspect of the DEM, in degrees
        tolerance
            Error tolerance in the trigonometric computations.

        Returns
        -------
        np.ndarray
            Angle of incidence in radians (maximum 90°).

        Notes
        -----
        This function is based on the R package TopoSol, authored by Matthew Olson.

        References
        ----------
        - Original R package: https://github.com/mattols/TopoSol
        """

        return PotentialSolarRadiation._angle_of_incidence_from_terms(
            zenith,
            azimuth,
            PotentialSolarRadiation._incidence_terms(slope, aspect),
            tolerance,
        )

    @staticmethod
    def _incidence_terms(
        slope: np.ndarray, aspect: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        The terrain terms of the angle of incidence, which do not depend on the sun
        position: the cosine and sine of the slope, and the aspect [rad] from south.
        """
        slope_rad = slope * TO_RAD
        aspect_rad = (aspect - 180) * TO_RAD
        return np.cos(slope_rad), np.sin(slope_rad), aspect_rad

    @staticmethod
    def _angle_of_incidence_from_terms(
        zenith: float,
        azimuth: float,
        terms: tuple[np.ndarray, np.ndarray, np.ndarray],
        tolerance: float = 10 ** (-6),
    ) -> np.ndarray:
        """
        The angle of incidence of :meth:`_calculate_angle_of_incidence`, from the
        terrain terms of :meth:`_incidence_terms`.
        """
        return np.arccos(
            PotentialSolarRadiation._cos_incidence_from_terms(
                zenith, azimuth, terms, tolerance
            )
        )

    @staticmethod
    def _cos_incidence_from_terms(
        zenith: float,
        azimuth: float,
        terms: tuple[np.ndarray, np.ndarray, np.ndarray],
        tolerance: float = 10 ** (-6),
    ) -> np.ndarray:
        """
        The cosine of the angle of incidence, from the terrain terms of
        :meth:`_incidence_terms`.

        The angle is at most 90°: the cosine is 0 for a surface facing away from
        the sun, which then gets no direct radiation (exactly 0, where the
        cosine of a 90° angle is 6e-17 in floating point).
        """
        cos_slope, sin_slope, aspect_rad = terms

        # Solar zenith and azimuth on a slope
        zenith_rad = zenith * TO_RAD
        azimuth_rad = azimuth * TO_RAD

        cosine_term = (np.cos(zenith_rad) * cos_slope) + (
            np.sin(zenith_rad) * sin_slope * np.cos(azimuth_rad - aspect_rad)
        )

        max_excess = np.nanmax(np.abs(cosine_term) - 1)
        if not max_excess < tolerance:
            raise ConfigurationError(
                "Argument of arccos is above or below 1.",
                item_name="cosine_term",
                item_value=max_excess + 1,
                reason="Value outside [-1, 1] range",
            )

        # An angle capped at 90°: a cosine between 0 and 1.
        return np.clip(cosine_term, 0, 1, out=cosine_term)

    def _save_potential_radiation_netcdf(
        self,
        radiation: np.ndarray,
        dem: rasterio.Dataset,
        masked_dem_data: np.ndarray,
        day_of_year: np.ndarray,
        output_path: str | None,
        output_filename: str = "daily_potential_radiation.nc",
    ) -> None:
        """
        Save the potential radiation to a netcdf file.

        Saves daily radiation arrays and computes/saves mean annual radiation.
        Creates two output files: one for daily radiation and one for annual mean.

        Parameters
        ----------
        radiation
            3D array of potential radiation (days × rows × cols) [W/m²].
        dem
            Rasterio dataset of the DEM at radiation resolution.
        masked_dem_data
            DEM data masked for catchment extent.
        day_of_year
            Array of day numbers (1-366).
        output_path
            Path to output directory.
        output_filename
            Filename for daily radiation output.
            Default is 'daily_potential_radiation.nc'.
        """
        full_path = Path(output_path) / output_filename
        logger.info(f"Saving to {str(full_path)} with CRS {self.catchment.dem.crs}")

        if not HAS_XARRAY:
            raise DependencyError(
                "xarray is required to save potential solar radiation data.",
                package_name="xarray",
                operation="PotentialSolarRadiation.save_potential_radiation_netcdf",
                install_command="pip install xarray",
            )
        if not HAS_NETCDF:
            raise DependencyError(
                "netCDF4 is required to save potential solar radiation data.",
                package_name="netCDF4",
                operation="PotentialSolarRadiation.save_potential_radiation_netcdf",
                install_command="pip install netCDF4",
            )

        # Build the full index grid independent of cell values: relying on
        # np.where(masked_dem_data) would drop any valid cell with elevation 0
        # and break the reshape below.
        rows, cols = np.indices(masked_dem_data.shape)
        xs, ys = rasterio.transform.xy(dem.transform, rows.ravel(), cols.ravel())
        xs = np.array(xs).reshape(masked_dem_data.shape)[0, :]
        ys = np.array(ys).reshape(masked_dem_data.shape)[:, 0]

        # The file is created with the first day only and filled day by day
        # below: converting the whole array to float32 at once would need half its
        # size again in memory (3 GB on a 20 m DEM of a few hundred km2).
        ds = xr.DataArray(
            radiation[:1].astype(np.float32),
            name="radiation",
            dims=["day_of_year", "y", "x"],
            coords={"x": xs, "y": ys, "day_of_year": day_of_year[:1]},
        )
        ds.attrs["units"] = "W m-2"
        ds.attrs["long_name"] = "daily mean potential clear-sky direct radiation"

        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=UserWarning)  # pyproj
            ds.rio.write_crs(self.catchment.dem.crs, inplace=True)

        ds.x.attrs["axis"] = "X"
        ds.x.attrs["long_name"] = "x coordinate of projection"
        ds.x.attrs["standard_name"] = "projection_x_coordinate"
        ds.x.attrs["units"] = "meter"

        ds.y.attrs["axis"] = "Y"
        ds.y.attrs["long_name"] = "y coordinate of projection"
        ds.y.attrs["standard_name"] = "projection_y_coordinate"
        ds.y.attrs["units"] = "meter"

        # float32 (7 significant digits, ample for W m-2) and zlib compression:
        # about 4.7 times smaller than raw float64, which reached several GB
        # per catchment on a 20 m DEM.
        # One chunk per day, as the days are written and read.
        encoding = {
            "radiation": {
                "dtype": "float32",
                "zlib": True,
                "complevel": 4,
                "chunksizes": (1, *radiation.shape[1:]),
            }
        }
        try:
            ds.to_netcdf(
                full_path,
                encoding=encoding,
                engine="netcdf4",
                unlimited_dims=["day_of_year"],
            )
            with Dataset(full_path, "a") as nc:
                for i in range(1, radiation.shape[0]):
                    nc["radiation"][i] = radiation[i].astype(np.float32)
                    nc["day_of_year"][i] = day_of_year[i]
            logger.info("File successfully written.")
        except OSError as e:
            logger.error(
                f"Error writing netCDF file to {full_path}: {e}", exc_info=True
            )
            raise ModelError(f"Error writing to file: {e}") from e
        except ValueError as e:
            logger.error(
                f"Invalid data for netCDF file {full_path}: {e}", exc_info=True
            )
            raise ModelError(f"Error writing to file: {e}") from e
        finally:
            try:
                ds.close()
            except (OSError, ValueError, AttributeError) as e:
                logger.warning(f"Error closing xarray dataset: {e}", exc_info=True)
