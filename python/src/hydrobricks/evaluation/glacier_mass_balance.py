"""Observed glacier mass balance as an auxiliary calibration signal.

This module brings observed glacier **mass balance** into the calibration layer as
an :class:`~hydrobricks.evaluation.base.AuxiliaryObservation`:
:class:`GlacierMassBalanceObservations` loads the observed balances from a CSV file
(:meth:`~GlacierMassBalanceObservations.from_csv`, with a GLAMOS preset
:meth:`~GlacierMassBalanceObservations.from_glamos`) and computes the matching
simulated balances from a run model (:meth:`~GlacierMassBalanceObservations.simulated`),
directly from the in-memory simulation output (no netCDF dump), so it can be used
inside a calibration loop.

Definition of the simulated mass balance
-----------------------------------------
We compute the **glaciological surface** mass balance, i.e. accumulation minus
ablation at the glacier surface, which is what the glaciological method (stakes,
as in GLAMOS) measures. Per glacier hydro unit *i* and period ``[t0, t1]``::

    B_i = S_i(t1) - S_i(t0) - Σ_{t0 < t <= t1} M_ice,i(t)

where ``S`` is the glacier snowpack water equivalent (a stock) and ``M_ice`` the
glacier ice-melt flux, both in mm w.e. over the glacierized area of the unit. Note
that the recorded series they come from use different area references — a brick
state is a depth over its land-cover area, a process output a depth already scaled
to the whole sub-basin — so the ice melt is rescaled to the glacier area in
:meth:`~GlacierMassBalanceObservations.simulated` before the difference is taken.
This follows from
``B = (P_snow + refreeze) - (M_snow + M_ice)`` and ``dS/dt = P_snow + refreeze -
M_snow``, so the snowfall, snowmelt and refreezing terms collapse into ``ΔS`` and
only the snowpack stock and the ice melt are needed.

The snow→ice transformation, however, takes snow out of the snowpack without it
leaving the glacier (``dS/dt`` gets an extra ``- T``), so the transferred amount
is added back::

    B_i = S_i(t1) - S_i(t0) - Σ M_ice,i(t) + Σ T_i(t)

Both transformation mechanisms are accounted for: the continuous
``snow_ice_transformation`` process (its recorded output, see
:meth:`~GlacierMassBalanceObservations.required_recordings`) and the
:class:`~hydrobricks.actions.ActionGlacierSnowToIceTransformation` action. The action
moves the whole glacier snowpack to the ice at the start of its date, before the
step is computed, so the amount it transfers is the snowpack recorded at the end of
the previous step; it is recovered from the recorded snowpack and the actions
registered on the model (:meth:`~hydrobricks.models.Model.add_action`).

This **flux-based surface** balance is preferred over a state difference
``Δ(snow + ice)`` because it excludes ice dynamics. With a delta-h glacier
evolution, the state difference per elevation band is contaminated by the dynamic
mass redistribution (it becomes a *geodetic* per-band balance), whereas GLAMOS
reports the *glaciological* (surface) balance per band. The flux formula stays a
clean surface balance whether or not the geometry evolves, and works with both
the default infinite ice storage and a finite ice storage.

Per-band mm w.e. is normalized by the **model's own (time-varying) glacier area**
per unit, for self-consistency with the simulated geometry.
"""

from __future__ import annotations

import logging
import warnings
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

from hydrobricks._exceptions import ConfigurationError, DataError
from hydrobricks.evaluation.base import AuxiliaryObservation, RecordingRequest

if TYPE_CHECKING:
    from hydrobricks.models.model import Model

logger = logging.getLogger(__name__)

BALANCE_TYPES = ("annual", "winter", "summer")

# Value-unit conversions to mm water equivalent.
_VALUE_UNIT_TO_MM = {"mm_we": 1.0, "m_we": 1000.0}
# Area-unit conversions to m2.
_AREA_UNIT_TO_M2 = {"m2": 1.0, "km2": 1e6}

_MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}

# Column layout (0-based) of the GLAMOS "fixdate" CSV products. Both the
# whole-glacier and the elevation-bins files share the first eight columns; they
# differ afterwards (the bins file carries the bin area and elevation bounds).
_GLAMOS_COLUMNS = {
    "whole": {
        "glacier_id": 1,
        "date_start": 2,
        "date_winter_end": 3,
        "date_end": 4,
        "Bw": 5,
        "Bs": 6,
        "Ba": 7,
    },
    "elevationbins": {
        "glacier_id": 1,
        "date_start": 2,
        "date_winter_end": 3,
        "date_end": 4,
        "Bw": 5,
        "Bs": 6,
        "Ba": 7,
        "band_area": 8,
        "band_lo": 9,
        "band_hi": 10,
    },
}
_GLAMOS_BALANCE_COLUMN = {"annual": "Ba", "winter": "Bw", "summer": "Bs"}


class GlacierMassBalanceObservations(AuxiliaryObservation):
    """Observed glacier mass balance, used as an auxiliary calibration signal.

    The observations are stored as a flat list of *targets*, each a single scalar
    value with its observation period and (optionally) its elevation band. The
    matching simulated values are produced by :meth:`simulated`, in the same order,
    so the two can be compared directly.

    Parameters
    ----------
    metric, weight, mode, tolerance, relative_tolerance
        Calibration configuration, see
        :class:`~hydrobricks.evaluation.base.AuxiliaryObservation`.

    Attributes
    ----------
    targets : list[dict]
        One entry per scalar observation, with keys ``t0``, ``t1`` (period bounds,
        ``pd.Timestamp``), ``value`` (mm w.e.), ``balance_type``, and ``band_lo`` /
        ``band_hi`` (m a.s.l., or ``None`` for a whole-glacier observation).
    granularity : str
        ``'whole'`` or ``'elevationbins'``.
    """

    def __init__(
        self,
        metric: str = "rmse",
        weight: float = 1.0,
        mode: str = "objective",
        tolerance: float | None = None,
        relative_tolerance: float | None = None,
    ) -> None:
        self.targets: list[dict[str, Any]] = []
        self.granularity: str | None = None
        self.metric = metric
        self.weight = weight
        self.mode = mode
        self.tolerance = tolerance
        self.relative_tolerance = relative_tolerance

    # ------------------------------------------------------------------ #
    # Loading
    # ------------------------------------------------------------------ #
    @classmethod
    def from_csv(
        cls,
        path: str | Path,
        value_col: str | int,
        balance_type: str = "annual",
        *,
        date_start_col: str | int | None = None,
        date_end_col: str | int | None = None,
        year_col: str | int | None = None,
        hydro_year_start: str | int = "October",
        band_lo_col: str | int | None = None,
        band_hi_col: str | int | None = None,
        band_area_col: str | int | None = None,
        value_unit: str = "mm_we",
        area_unit: str = "km2",
        date_format: str | None = None,
        glacier_id_col: str | int | None = None,
        glacier_id: str | None = None,
        start_date: str | pd.Timestamp | None = None,
        end_date: str | pd.Timestamp | None = None,
        skiprows: int = 0,
        metric: str = "rmse",
        weight: float = 1.0,
        mode: str = "objective",
        tolerance: float | None = None,
        relative_tolerance: float | None = None,
        **read_csv_kwargs: Any,
    ) -> GlacierMassBalanceObservations:
        """Load observed glacier mass balance from a generic CSV file.

        Each row is one observed balance for ``balance_type``. The observation
        period is given either by explicit ``date_start_col`` / ``date_end_col``,
        or derived from a ``year_col`` using a ``hydro_year_start`` month (the
        period runs from the 1st of that month of the year to the day before it a
        year later — e.g. October → Oct 1 to Sep 30 of the next year; January →
        the calendar year). Provide ``band_*`` columns to load per-elevation-band
        balances. Call once per balance type for files with several
        (winter/summer/annual) value columns, or use :meth:`from_glamos`.

        Parameters
        ----------
        path
            Path to the CSV file.
        value_col
            Column (name or 0-based index) holding the mass-balance value.
        balance_type
            What ``value_col`` represents: ``'annual'``, ``'winter'`` or
            ``'summer'`` (used only as a label).
        date_start_col, date_end_col
            Columns with the period start/end dates (explicit-period mode).
        year_col, hydro_year_start
            Alternative to explicit dates: a year column and the month the
            hydrological year starts (name or 1-12).
        band_lo_col, band_hi_col, band_area_col
            Columns with the elevation-band bounds [m] and area, for per-band data.
        value_unit, area_unit
            Units of the value (``'mm_we'`` or ``'m_we'``) and band area
            (``'km2'`` or ``'m2'``); normalized to mm w.e. and m2.
        date_format
            Optional explicit date format; otherwise dates are inferred.
        glacier_id_col, glacier_id
            Optional column and value to filter a single glacier from a multi-glacier
            file.
        start_date, end_date
            Keep only observations whose period lies fully within this range.
        skiprows
            Rows to skip at the top of the file (metadata header).
        metric, weight, mode, tolerance, relative_tolerance
            Calibration configuration (see the class docstring).
        **read_csv_kwargs
            Extra keyword arguments forwarded to ``pandas.read_csv``.

        Returns
        -------
        The populated observations object.
        """
        cls._check_balance_type(balance_type)
        if value_unit not in _VALUE_UNIT_TO_MM:
            raise ConfigurationError(
                f"Unknown value_unit '{value_unit}'.",
                item_name="value_unit",
                item_value=value_unit,
                reason=f"Expected {tuple(_VALUE_UNIT_TO_MM)}",
            )
        if area_unit not in _AREA_UNIT_TO_M2:
            raise ConfigurationError(
                f"Unknown area_unit '{area_unit}'.",
                item_name="area_unit",
                item_value=area_unit,
                reason=f"Expected {tuple(_AREA_UNIT_TO_M2)}",
            )

        df = pd.read_csv(path, skiprows=skiprows, **read_csv_kwargs)
        if glacier_id_col is not None and glacier_id is not None:
            col = cls._column(df, glacier_id_col)
            df = df[col.astype(str).str.strip() == glacier_id]
            if df.empty:
                raise DataError(f"No rows found for glacier id '{glacier_id}'.")

        # Period bounds.
        if date_start_col is not None and date_end_col is not None:
            t0 = pd.to_datetime(
                cls._column(df, date_start_col), format=date_format, errors="coerce"
            )
            t1 = pd.to_datetime(
                cls._column(df, date_end_col), format=date_format, errors="coerce"
            )
        elif year_col is not None:
            years = pd.to_numeric(cls._column(df, year_col), errors="coerce")
            t0, t1 = cls._period_from_year(years, hydro_year_start)
        else:
            raise ConfigurationError(
                "Provide either date_start_col + date_end_col, or year_col.",
                item_name="period",
                reason="No period specification",
            )

        values = (
            pd.to_numeric(cls._column(df, value_col), errors="coerce")
            * _VALUE_UNIT_TO_MM[value_unit]
        )
        bands = None
        if band_lo_col is not None and band_hi_col is not None:
            lo = pd.to_numeric(cls._column(df, band_lo_col), errors="coerce")
            hi = pd.to_numeric(cls._column(df, band_hi_col), errors="coerce")
            bands = (lo.to_numpy(), hi.to_numpy())

        obj = cls(
            metric=metric,
            weight=weight,
            mode=mode,
            tolerance=tolerance,
            relative_tolerance=relative_tolerance,
        )
        obj.granularity = "elevationbins" if bands is not None else "whole"
        obj._add_targets(
            t0.to_numpy(), t1.to_numpy(), values.to_numpy(), balance_type, bands
        )
        if start_date is not None or end_date is not None:
            obj.restrict_to_period(start_date, end_date)
        if not obj.targets:
            logger.warning("No glacier mass-balance observations loaded from %s.", path)
        return obj

    @classmethod
    def from_glamos(
        cls,
        path: str | Path,
        kind: str = "whole",
        glacier_id: str | None = None,
        balance_types: tuple[str, ...] | list[str] = ("annual",),
        start_date: str | pd.Timestamp | None = None,
        end_date: str | pd.Timestamp | None = None,
        metric: str = "rmse",
        weight: float = 1.0,
        mode: str = "objective",
        tolerance: float | None = None,
        relative_tolerance: float | None = None,
    ) -> GlacierMassBalanceObservations:
        """Load a GLAMOS "fixdate" mass-balance CSV file (preset over the CSV reader).

        Handles the GLAMOS file layout (metadata/citation header rows, a
        ``date_start`` short-name header row, then a units row).
        The observation periods are taken from the per-row dates, so the hydrological
        year of the data is respected without any extra configuration.

        Parameters
        ----------
        path
            Path to the GLAMOS CSV file.
        kind
            ``'whole'`` for the whole-glacier file (one value per period) or
            ``'elevationbins'`` for the per-elevation-bin file.
        glacier_id
            If given, keep only the rows of this glacier id (e.g. ``'B43-03'``).
        balance_types
            Which balances to use among ``'annual'`` (Ba), ``'winter'`` (Bw) and
            ``'summer'`` (Bs).
        start_date, end_date
            Keep only observations whose period lies fully within this range.
        metric, weight, mode, tolerance, relative_tolerance
            Calibration configuration (see the class docstring).

        Returns
        -------
        The populated observations object.
        """
        if kind not in _GLAMOS_COLUMNS:
            raise ConfigurationError(
                f"Unknown GLAMOS file kind '{kind}'.",
                item_name="kind",
                item_value=kind,
                reason="Expected 'whole' or 'elevationbins'",
            )
        for bt in balance_types:
            cls._check_balance_type(bt)

        cols = _GLAMOS_COLUMNS[kind]
        frame = cls._read_glamos_table(path, cols)
        if glacier_id is not None:
            frame = frame[frame["glacier_id"].astype(str).str.strip() == glacier_id]
            if frame.empty:
                raise DataError(
                    f"No rows found for glacier id '{glacier_id}' in {path}."
                )

        obj = cls(
            metric=metric,
            weight=weight,
            mode=mode,
            tolerance=tolerance,
            relative_tolerance=relative_tolerance,
        )
        obj.granularity = kind
        is_bins = kind == "elevationbins"
        bands = (
            (frame["band_lo"].to_numpy(), frame["band_hi"].to_numpy())
            if is_bins
            else None
        )
        for balance_type in balance_types:
            if balance_type == "annual":
                t0, t1 = frame["date_start"], frame["date_end"]
            elif balance_type == "winter":
                t0, t1 = frame["date_start"], frame["date_winter_end"]
            else:  # summer
                t0, t1 = frame["date_winter_end"], frame["date_end"]
            obj._add_targets(
                t0.to_numpy(),
                t1.to_numpy(),
                frame[_GLAMOS_BALANCE_COLUMN[balance_type]].to_numpy(),
                balance_type,
                bands,
            )

        if start_date is not None or end_date is not None:
            obj.restrict_to_period(start_date, end_date)
        if not obj.targets:
            logger.warning("No glacier mass-balance observations loaded from %s.", path)
        return obj

    @classmethod
    def from_glamos_by_type(
        cls,
        path: str | Path,
        kind: str = "whole",
        glacier_id: str | None = None,
        balance_types: tuple[str, ...] | list[str] = BALANCE_TYPES,
        start_date: str | pd.Timestamp | None = None,
        end_date: str | pd.Timestamp | None = None,
        metric: str = "rmse",
        total_weight: float = 1.0,
        weight_shares: dict[str, float] | None = None,
        mode: str = "objective",
        tolerance: float | None = None,
        relative_tolerance: float | None = None,
    ) -> list[GlacierMassBalanceObservations]:
        """Load a GLAMOS file as one **separate signal per balance type**.

        This is the recommended way to calibrate on seasonal mass balances, and the
        counterpart of :meth:`from_glamos` (which pools every requested type into a
        single signal). Returns a list ready to be passed as ``extra_observations``.

        Why separate signals
        --------------------
        Pooled into one signal, the annual, winter and summer balances are
        concatenated into a single vector scored by a single metric. The benchmark
        that metric is normalized against (see
        :func:`~hydrobricks.evaluation.metrics.to_skill`) is then the spread of that
        pooled vector, which is dominated by the seasonal contrast (winter and summer
        means of opposite sign, hundreds to thousands of mm w.e. apart) rather than
        by the interannual variability the melt parameters control. A model that only
        reproduces the seasonal cycle already scores well, while possibly being worse
        than the per-season climatology on each season taken alone. Split, each
        signal is scored against its own benchmark, carries its own weight, and -- in
        ``'constraint'`` mode -- its own tolerance, relative to its own observed mean.

        Missing balance types
        ---------------------
        Seasonal balances are not always reported: many series (WGMS entries,
        geodetic surveys, most non-Swiss monitoring) carry the annual balance only,
        and GLAMOS itself leaves the winter date and the Bw/Bs columns empty for some
        glaciers and years. A requested type with no usable row is **skipped** (with
        a log message) rather than returned as an empty signal, since an unscorable
        signal would make every calibration run fail its objective. ``weight_shares``
        is renormalized over the types actually found, so the mass balance keeps the
        same overall say against the discharge whatever the source provides.

        Parameters
        ----------
        path, kind, glacier_id, start_date, end_date
            As in :meth:`from_glamos`.
        balance_types
            The types to look for, among ``'annual'``, ``'winter'`` and
            ``'summer'``. Types absent from the file are skipped.
        metric, mode, tolerance, relative_tolerance
            Calibration configuration, applied to every returned signal (see the
            class docstring).
        total_weight
            Weight of the mass balance as a whole, distributed over the returned
            signals. With the default ``weight_shares`` each gets an equal share.
        weight_shares
            Relative share per balance type, e.g.
            ``{'annual': 2.0, 'winter': 1.0, 'summer': 1.0}`` to give the annual
            balance twice the weight of each season. Only the ratios matter: the
            shares are renormalized over the types found so they always sum to
            ``total_weight``. Types missing from the mapping default to a share of
            1.0. Ignored in ``'constraint'`` mode, where signals filter rather than
            score.

        Returns
        -------
        list[GlacierMassBalanceObservations]
            One signal per available balance type, in the order of
            ``balance_types``.

        Raises
        ------
        DataError
            If none of the requested balance types has a usable observation.
        """
        signals = []
        found = []
        missing = []
        for balance_type in balance_types:
            cls._check_balance_type(balance_type)
            signal = cls.from_glamos(
                path,
                kind=kind,
                glacier_id=glacier_id,
                balance_types=(balance_type,),
                start_date=start_date,
                end_date=end_date,
                metric=metric,
                mode=mode,
                tolerance=tolerance,
                relative_tolerance=relative_tolerance,
            )
            if len(signal) == 0:
                missing.append(balance_type)
                continue
            signals.append(signal)
            found.append(balance_type)

        if not signals:
            raise DataError(
                f"None of the balance types {tuple(balance_types)} has a usable "
                f"observation in {path}.",
                data_type="glacier mass balance",
                reason="No balance type available",
            )
        if missing:
            logger.info(
                "No %s glacier mass balance in %s; keeping %s.",
                "/".join(missing),
                path,
                "/".join(found),
            )

        shares = weight_shares or {}
        share_values = [float(shares.get(bt, 1.0)) for bt in found]
        share_total = sum(share_values)
        for signal, share in zip(signals, share_values):
            signal.weight = total_weight * share / share_total

        return signals

    # ------------------------------------------------------------------ #
    # AuxiliaryObservation interface
    # ------------------------------------------------------------------ #
    @property
    def name(self) -> str:
        """Label naming the balance type and granularity, for messages."""
        balance_type = self.balance_type or "mixed"
        return f"glacier mass balance ({balance_type}, {self.granularity or 'whole'})"

    def observed(self) -> np.ndarray:
        """The observed mass-balance values [mm w.e.], one per target."""
        return np.array([t["value"] for t in self.targets], dtype=float)

    def required_recordings(self, model: Model) -> RecordingRequest:
        """The glacier series needed by :meth:`simulated` for each glacier cover.

        For each glacier land cover this records the snowpack snow content, the ice
        melt output, the snow→ice transformation output when the model has that
        process, and (once) the land-cover fractions — the exact inputs of the
        flux-based surface balance. A targeted alternative to ``record_all=True``.
        """
        glacier_covers = [
            name
            for name, cover_type in zip(model.land_cover_names, model.land_cover_types)
            if cover_type == "glacier"
        ]
        request = RecordingRequest(fractions=True)
        for cover in glacier_covers:
            request.brick_states.append((f"{cover}_snowpack", "snow_content"))
            request.process_outputs.append((cover, "melt", "output"))
            if _has_snow_ice_process(model):
                request.process_outputs.append(
                    (f"{cover}_snowpack", "snow_ice_transfo", "output")
                )
        return request

    def simulated(self, model: Model) -> np.ndarray:
        """Compute the simulated glacier mass balance matching each observation.

        For each target the flux-based surface balance
        ``B_i = ΔS_i − Σ M_ice,i + Σ T_i`` (``T`` being the snow→ice transformation,
        see the module docstring) is evaluated per glacier hydro unit over the
        target's period, then aggregated (area-weighted by the model's time-varying
        glacier area) to the target's
        granularity — over all glacierized units for a whole-glacier target, or over
        the units whose elevation lies in the band for an elevation-bin target.

        The glacier snowpack, ice melt and land-cover fractions must have been
        recorded in memory — either with ``record_all=True`` or by recording the
        specific items (see :meth:`required_recordings`, applied via
        ``configure_recording(model)`` before ``model.setup()``).

        Returns
        -------
        np.ndarray
            Simulated mass balance [mm w.e.], aligned 1:1 with :meth:`observed`.
            Entries are NaN where the period falls outside the simulation or where
            no glacier area is available.
        """
        if not self.targets:
            return np.array([], dtype=float)

        glacier_covers = [
            name
            for name, cover_type in zip(model.land_cover_names, model.land_cover_types)
            if cover_type == "glacier"
        ]
        if not glacier_covers:
            raise ConfigurationError(
                "The model has no glacier land cover; cannot compute a glacier "
                "mass balance.",
                item_name="land_cover_types",
                reason="No glacier cover",
            )

        time = model.get_recorded_time()  # DatetimeIndex (n_time)

        # Snowpack SWE and ice melt over all glacier covers (n_units, n_time), both
        # expressed in mm w.e. over the glacierized area of the unit.
        #
        # The two recorded series do NOT share the same area reference: a brick
        # *state* (``snow_content``) is a depth over its own land-cover area, whereas
        # a process *output* is a flux already scaled by the flux area fraction
        # (unit area / basin area * land-cover fraction, see ``Flux::SetAmount`` in
        # the core), i.e. a depth over the whole sub-basin. The ice melt therefore has
        # to be converted back to the glacier area before it can be subtracted from
        # the snowpack change — without it the ablation term is under-counted by one
        # to two orders of magnitude and the balance collapses towards ``dS`` alone.
        areas = model.get_recorded_hydro_unit_areas()  # (n_units,)
        basin_area = float(np.sum(areas))
        has_transfo_process = _has_snow_ice_process(model)
        action_steps = _snow_to_ice_action_steps(model, time)
        snow_weighted = 0.0  # sum over covers of snow depth * cover area
        melt_weighted = 0.0  # sum over covers of ice melt * cover area
        # Sum over covers of the snow→ice transfer * cover area, booked at the step
        # it happens; the action transfers (``prev``) are expressed over the glacier
        # area of the previous step, the continuous ones (``now``) over the current.
        transfo_now_weighted = 0.0
        transfo_prev_weighted = 0.0
        glacier_area = 0.0  # (n_units, n_time), the time-varying glacier area
        for cover in glacier_covers:
            s = model.get_recorded_hydro_unit_values(f"{cover}_snowpack:snow_content")
            m = model.get_recorded_hydro_unit_values(f"{cover}:melt:output")
            frac = model.get_recorded_hydro_unit_fractions(cover)  # (n_units, n_time)
            area = np.nan_to_num(frac) * areas[:, None]
            # Depth over the cover area, weighted by that area: for the state this is
            # ``s * area``; for the flux the conversion (* basin_area / area) and the
            # weighting (* area) cancel, leaving ``m * basin_area``.
            sw = np.nan_to_num(s) * area
            snow_weighted = snow_weighted + sw
            melt_weighted = melt_weighted + np.nan_to_num(m) * basin_area
            glacier_area = glacier_area + area
            if has_transfo_process:
                # A flux into a brick of the same unit is recorded over the land
                # cover (unlike the ice melt, which goes to the outlet); ask for that
                # basis explicitly rather than relying on the recorded one.
                t = model.get_recorded_hydro_unit_values(
                    f"{cover}_snowpack:snow_ice_transfo:output", basis="land_cover"
                )
                transfo_now_weighted = transfo_now_weighted + np.nan_to_num(t) * area
            steps = action_steps.get(cover)
            if steps is not None and steps.size:
                # The action empties the snowpack at the start of the step: the
                # amount moved to the ice is the snowpack at the end of the step
                # before (positive part, as the action skips empty snowpacks).
                tw = np.zeros_like(sw)
                tw[:, steps] = np.maximum(sw[:, steps - 1], 0.0)
                transfo_prev_weighted = transfo_prev_weighted + tw

        glacier_area = np.broadcast_to(glacier_area, (len(areas), len(time)))
        prev_area = np.concatenate([glacier_area[:, :1], glacier_area[:, :-1]], axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            snow = np.where(glacier_area > 0, snow_weighted / glacier_area, np.nan)
            ice_melt = np.where(glacier_area > 0, melt_weighted / glacier_area, np.nan)
            transfo = np.where(
                glacier_area > 0, transfo_now_weighted / glacier_area, 0.0
            ) + np.where(prev_area > 0, transfo_prev_weighted / prev_area, 0.0)

        # Unit elevations, aligned to the recorded (descending-elevation) order.
        recorded_ids = model.get_recorded_hydro_unit_ids()
        elev_by_id = _elevation_by_id(model)
        elevations = np.array([elev_by_id[int(i)] for i in recorded_ids], dtype=float)

        sim = np.full(len(self.targets), np.nan, dtype=float)
        for k, target in enumerate(self.targets):
            i0 = _date_index(time, target["t0"])
            i1 = _date_index(time, target["t1"])
            if i0 is None or i1 is None or i1 <= i0:
                continue

            # Per-unit surface balance over the period (mm w.e.).
            d_snow = snow[:, i1] - snow[:, i0]
            cum_ice_melt = np.nansum(ice_melt[:, i0 + 1 : i1 + 1], axis=1)
            # Snow turned into ice left the snowpack but not the glacier.
            cum_transfo = np.nansum(transfo[:, i0 + 1 : i1 + 1], axis=1)
            balance_unit = d_snow - cum_ice_melt + cum_transfo

            # Representative glacier area per unit over the period (for weighting).
            # Units never glacierized over the period give an all-NaN slice (a
            # harmless empty-slice warning); they are dropped by the mask below.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", category=RuntimeWarning)
                weight = np.nanmean(glacier_area[:, i0 : i1 + 1], axis=1)

            mask = np.isfinite(balance_unit) & np.isfinite(weight) & (weight > 0)
            if target["band_lo"] is not None:
                mask &= (elevations >= target["band_lo"]) & (
                    elevations < target["band_hi"]
                )
            if not np.any(mask):
                continue

            sim[k] = np.sum(balance_unit[mask] * weight[mask]) / np.sum(weight[mask])

        return sim

    def restrict_to_period(
        self,
        start: str | pd.Timestamp | None,
        end: str | pd.Timestamp | None,
    ) -> None:
        """Keep only targets whose period lies fully within ``[start, end]``."""
        start = pd.Timestamp(start) if start is not None else None
        end = pd.Timestamp(end) if end is not None else None
        kept = []
        for t in self.targets:
            if start is not None and t["t0"] < start:
                continue
            if end is not None and t["t1"] > end:
                continue
            kept.append(t)
        dropped = len(self.targets) - len(kept)
        if dropped:
            logger.info(
                "Dropped %d glacier mass-balance observation(s) outside the "
                "simulation period.",
                dropped,
            )
        self.targets = kept

    @property
    def balance_type(self) -> str | None:
        """The balance type of this signal, or ``None`` if it holds several.

        A signal built by :meth:`from_glamos_by_type` (or by :meth:`from_csv`, which
        loads one type per call) holds a single type, which labels it in outputs and
        plots. :meth:`from_glamos` with several ``balance_types`` pools them, and
        this returns ``None``.
        """
        types = {t["balance_type"] for t in self.targets}
        return types.pop() if len(types) == 1 else None

    @property
    def balance_types(self) -> tuple[str, ...]:
        """The balance types present in the targets, in canonical order."""
        present = {t["balance_type"] for t in self.targets}
        return tuple(bt for bt in BALANCE_TYPES if bt in present)

    @property
    def values(self) -> np.ndarray:
        """Alias of :meth:`observed` (observed values [mm w.e.])."""
        return self.observed()

    def __len__(self) -> int:
        return len(self.targets)

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _add_targets(
        self,
        t0: np.ndarray,
        t1: np.ndarray,
        values: np.ndarray,
        balance_type: str,
        bands: tuple[np.ndarray, np.ndarray] | None,
    ) -> None:
        """Append one target per row, dropping rows with a missing value or period."""
        for i in range(len(values)):
            value, a, b = values[i], t0[i], t1[i]
            if pd.isna(value) or pd.isna(a) or pd.isna(b):
                continue
            self.targets.append(
                {
                    "t0": pd.Timestamp(a),
                    "t1": pd.Timestamp(b),
                    "value": float(value),
                    "balance_type": balance_type,
                    "band_lo": float(bands[0][i]) if bands is not None else None,
                    "band_hi": float(bands[1][i]) if bands is not None else None,
                }
            )

    @staticmethod
    def _check_balance_type(balance_type: str) -> None:
        if balance_type not in BALANCE_TYPES:
            raise ConfigurationError(
                f"Unknown balance type '{balance_type}'.",
                item_name="balance_type",
                item_value=balance_type,
                reason=f"Expected one of {BALANCE_TYPES}",
            )

    @staticmethod
    def _column(df: pd.DataFrame, col: str | int) -> pd.Series:
        """Select a column by name or 0-based position."""
        if isinstance(col, int):
            return df.iloc[:, col]
        return df[col]

    @staticmethod
    def _period_from_year(
        years: pd.Series, hydro_year_start: str | int
    ) -> tuple[pd.Series, pd.Series]:
        """Build [start, end] periods from a year column and a start month."""
        if isinstance(hydro_year_start, str):
            month = _MONTHS.get(hydro_year_start.strip().lower())
            if month is None:
                raise ConfigurationError(
                    f"Unknown month '{hydro_year_start}'.",
                    item_name="hydro_year_start",
                    item_value=hydro_year_start,
                    reason="Expected a full English month name or 1-12",
                )
        else:
            month = int(hydro_year_start)
        t0 = pd.to_datetime({"year": years, "month": month, "day": 1}, errors="coerce")
        # End = one year later minus one day (Oct 1 Y -> Sep 30 Y+1; Jan -> Dec 31 Y).
        t1 = t0 + pd.DateOffset(years=1) - pd.Timedelta(days=1)
        return t0, t1

    @staticmethod
    def _read_glamos_table(path: str | Path, cols: dict[str, int]) -> pd.DataFrame:
        """Read a GLAMOS CSV into a normalized DataFrame using column positions.

        The data start is detected automatically (the first row whose
        ``date_start`` column parses as a date), so a varying number of metadata
        header rows is tolerated.
        """
        # GLAMOS files are ragged: metadata/citation rows have few fields while the
        # unquoted "observer" field of the data rows contains extra commas. Force a
        # fixed, wide set of positional columns so the parser does not infer the
        # column count from the first line (the only columns used are 0..10).
        raw = pd.read_csv(
            path,
            header=None,
            dtype=str,
            names=range(40),
            engine="python",
            skip_blank_lines=False,
            encoding="utf-8",
        )
        date_col = cols["date_start"]

        data_start = None
        for i in range(len(raw)):
            parsed = _parse_glamos_dates(pd.Series([raw.iat[i, date_col]]))
            if parsed.notna().iloc[0]:
                data_start = i
                break
        if data_start is None:
            raise DataError(f"Could not find any dated data row in {path}.")

        data = raw.iloc[data_start:].reset_index(drop=True)
        out = pd.DataFrame()
        out["glacier_id"] = data.iloc[:, cols["glacier_id"]]
        out["date_start"] = _parse_glamos_dates(data.iloc[:, cols["date_start"]])
        out["date_winter_end"] = _parse_glamos_dates(
            data.iloc[:, cols["date_winter_end"]]
        )
        out["date_end"] = _parse_glamos_dates(data.iloc[:, cols["date_end"]])
        for key in ("Bw", "Bs", "Ba"):
            out[key] = pd.to_numeric(data.iloc[:, cols[key]], errors="coerce")
        if "band_lo" in cols:
            out["band_lo"] = pd.to_numeric(
                data.iloc[:, cols["band_lo"]], errors="coerce"
            )
            out["band_hi"] = pd.to_numeric(
                data.iloc[:, cols["band_hi"]], errors="coerce"
            )
            out["band_area"] = (
                pd.to_numeric(data.iloc[:, cols["band_area"]], errors="coerce") * 1e6
            )

        return out.dropna(subset=["date_start", "date_end"]).reset_index(drop=True)


def _has_snow_ice_process(model: Model) -> bool:
    """Whether the model has the continuous snow→ice transformation process."""
    options = getattr(model, "options", None) or {}
    return bool(options.get("snow_ice_transformation"))


def _snow_to_ice_action_steps(model: Model, time: pd.DatetimeIndex) -> dict:
    """Steps at which a snow-to-ice transformation action fires, per glacier cover.

    The recursive action fires at the start of every step whose date matches its
    month and day (see ``Action::ApplyIfRecursive``), except the very first step of
    the run (actions are only triggered when the clock advances). Returns a mapping
    from land cover name to the integer step indices (all ``>= 1``).
    """
    steps: dict[str, np.ndarray] = {}
    if len(time) < 2:
        return steps
    for action in getattr(model, "actions", None) or []:
        if getattr(action, "name", None) != "ActionGlacierSnowToIceTransformation":
            continue
        cover = action.get_land_cover_name()
        hit = (time.month == action.get_month()) & (time.day == action.get_day())
        hit[0] = False
        idx = np.flatnonzero(hit)
        steps[cover] = np.union1d(steps.get(cover, np.array([], dtype=int)), idx)
    return steps


def _elevation_by_id(model: Model) -> dict[int, float]:
    """Map hydro unit id -> elevation [m] from the model spatial structure."""
    hu = model.spatial_structure.hydro_units
    ids = hu[("id", "-")].to_numpy()
    elevations = hu[("elevation", "m")].to_numpy()
    return {int(i): float(e) for i, e in zip(ids, elevations)}


def _date_index(time: pd.DatetimeIndex, date: pd.Timestamp) -> int | None:
    """Index of ``date`` in the daily time axis, or None if out of range."""
    if date < time[0] or date > time[-1]:
        return None
    pos = int(time.get_indexer([date], method="nearest")[0])
    return pos if pos >= 0 else None


def _parse_glamos_dates(series: pd.Series) -> pd.Series:
    """Parse a date column that mixes ``yyyy-mm-dd`` and ``dd/mm/yyyy`` formats.

    The two GLAMOS formats are parsed explicitly (rather than with a single
    ``dayfirst`` pass) because ``dayfirst=True`` misreads ISO ``yyyy-mm-dd`` dates.
    Anything not matching either is left to a generic day-first parse.
    """
    text = series.astype(str).str.strip()
    out = pd.to_datetime(text, format="%Y-%m-%d", errors="coerce")
    missing = out.isna()
    if missing.any():
        out[missing] = pd.to_datetime(text[missing], format="%d/%m/%Y", errors="coerce")
    missing = out.isna()
    if missing.any():
        out[missing] = pd.to_datetime(text[missing], dayfirst=True, errors="coerce")
    return out
