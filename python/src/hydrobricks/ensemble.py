"""Parameter uncertainty: keep several parameter sets and run them all.

A calibration returns one best set, but many sets usually fit the observations
almost as well, and they do not agree on the future. The objects here make that
spread explicit:

1. :class:`ParameterEnsemble` — N parameter sets as a table (one row per set),
   read from and written to a plain CSV file. Build it from a finished
   calibration with :meth:`ParameterEnsemble.from_sampler` (best ``keep`` sets,
   or every set above a behavioural ``threshold``), or from a CSV someone else
   produced with :meth:`ParameterEnsemble.from_csv`.
2. :func:`run_ensemble` — runs a set-up model once per set and returns an
   :class:`EnsembleRun`: the simulated series per set, the metrics per set, and
   the quantile bands.

In Python::

    sampler = trainer.calibrate(spot_setup, 'mc', 5000)
    ens = hb.ParameterEnsemble.from_sampler(sampler, threshold=0.7, keep=50)
    ens.to_csv('parameter_sets.csv')

    run = hb.run_ensemble(model, parameters, ens, forcing=forcing,
                          observations=obs, periods=periods,
                          metrics=['kge_2012', 'nse'])
    run.quantiles([0.05, 0.5, 0.95])    # the uncertainty band
    run.score_summary()                 # the spread of the scores

The same thing is declared as data in a project file (an ``ensemble`` section,
see :mod:`hydrobricks.project`) and aggregated over a whole study matrix
(:meth:`hydrobricks.study.Study.assess_ensemble`).

**The sets must come from a sampler that explores.** The best 50 sets of a DDS
or SCE-UA run are near-duplicates of each other — those algorithms converge, on
purpose — so their band is far too narrow to mean anything. A parameter
uncertainty sample comes from ``'mc'``, ``'lhs'``, ``'dream'`` or ``'demcz'``
with a behavioural threshold (GLUE), or from the Pareto front of a
multi-objective run (``pareto=True``). The selection warns when the retained
sets cover a negligible part of the parameter ranges.

The CSV format is one row per set, with a reserved ``set_id`` column, the
score(s) the sets were selected on (``score``, or ``score1``, ``score2``, ...
for a multi-objective calibration) and one column per parameter, by the name
used in the project file (an alias such as ``a_snow``, or
``component:name``)::

    set_id,score,a_snow,A,k_quick
    0,0.871,2.91,284.0,0.0712
    1,0.869,3.04,271.5,0.0698

The values are always *real* parameter values, higher-is-better scores: never
the optimizer-space values SPOTPY stores in its own database (see
:func:`hydrobricks.trainer.get_results`).
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterator, Sequence

import numpy as np
import pandas as pd

from hydrobricks._exceptions import ConfigurationError, DataError
from hydrobricks._utils import run_model_once
from hydrobricks.trainer import _WORST_PENALTY

if TYPE_CHECKING:
    from hydrobricks.evaluation.discharge import DischargeObservations
    from hydrobricks.forcing import Forcing
    from hydrobricks.models.model import Model
    from hydrobricks.parameters import ParameterSet, ParameterTransform
    from hydrobricks.periods import Periods

logger = logging.getLogger(__name__)

#: The ``set_id`` column: the identity of a set, kept through every selection so
#: a set can be traced back to the run that produced it.
SET_ID = "set_id"

#: Columns of the table that are not parameters.
RESERVED_COLUMNS = (SET_ID, "source")

# A rejected parameter set is stored with a large finite penalty rather than
# -inf (see trainer._WORST_PENALTY), so a rejected run cannot be told from a
# real score by np.isfinite: everything at or below half the penalty is one.
_REJECTED_LIMIT = -_WORST_PENALTY / 2

# Below this fraction of the parameter ranges, the retained sets are considered
# indistinguishable and the selection warns (see the module docstring).
_DEGENERATE_SPREAD = 0.01


def parameter_ranges(
    parameters: ParameterSet | None, names: Sequence[str]
) -> dict[str, tuple[float, float]]:
    """The ``(min, max)`` range of each named parameter that has a scalar one.

    The ranges an ensemble is measured against (deduplication tolerance,
    coverage of the parameter space). Unknown names, monthly parameters and
    parameters without bounds are left out.
    """
    ranges: dict[str, tuple[float, float]] = {}
    if parameters is None:
        return ranges
    for name in names:
        if not parameters.has(str(name)):
            continue
        index = parameters._get_parameter_index(str(name))
        low = parameters.parameters.loc[index, "min"]
        high = parameters.parameters.loc[index, "max"]
        if low is None or high is None or isinstance(low, list):
            continue
        ranges[str(name)] = (float(low), float(high))
    return ranges


def parameter_transforms(
    parameters: ParameterSet | None, names: Sequence[str]
) -> dict[str, ParameterTransform]:
    """The transform of each named parameter that is not on a linear scale.

    The sets are compared in the space they were sampled in: a parameter on a
    log scale (see :class:`~hydrobricks.parameters.ParamSpec`) is measured in
    decades, not in real units.
    """
    transforms: dict[str, ParameterTransform] = {}
    if parameters is None:
        return transforms
    for name in names:
        transform = parameters.get_transform(str(name))
        if transform is not None:
            transforms[str(name)] = transform
    return transforms


def _to_sampled(values: Any, transform: ParameterTransform | None) -> np.ndarray:
    """Values mapped to the sampled space (NaN where the transform is undefined)."""
    values = np.asarray(values, dtype=float)
    if transform is None:
        return values
    out = np.full(values.shape, np.nan)
    for i, value in np.ndenumerate(values):
        try:
            out[i] = transform.to_transformed(float(value))
        except (ValueError, OverflowError):
            pass
    return out


def _score_columns(columns: Sequence[str]) -> list[str]:
    """The score columns of a table, in order ('score', or 'score1', ...)."""
    if "score" in columns:
        return ["score"]
    return sorted(
        (c for c in columns if c.startswith("score") and c[len("score") :].isdigit()),
        key=lambda c: int(c[len("score") :]),
    )


class ParameterEnsemble:
    """N parameter sets, with the score they were selected on.

    A thin wrapper around a DataFrame (:attr:`table`) with one row per set: the
    reserved columns (``set_id``, the score(s), ``source``) and one column per
    parameter, holding **real** parameter values. Iterating yields one
    ``{name: value}`` mapping per set, ready for
    :meth:`~hydrobricks.parameters.ParameterSet.set_values`.

    Parameters
    ----------
    table
        The sets, as a DataFrame. A missing ``set_id`` column is filled with the
        row positions. Any column that is not reserved is a parameter.
    ranges
        The ``{name: (min, max)}`` the sets were sampled in, when known (it is
        when the ensemble comes from a calibration). Used to report the spread
        as a fraction of the explored range, and to scale ``dedup_tol``.
    name
        Optional label, carried into messages.
    transforms
        The ``{name: ParameterTransform}`` of the parameters not sampled on a
        linear scale (see :func:`parameter_transforms`). The distances between
        sets (``dedup_tol``) and the spreads are then measured in the sampled
        space: a log-scaled parameter in decades.

    Raises
    ------
    ConfigurationError
        If the table holds no parameter column.
    """

    def __init__(
        self,
        table: pd.DataFrame,
        ranges: dict[str, tuple[float, float]] | None = None,
        name: str | None = None,
        transforms: dict[str, ParameterTransform] | None = None,
    ) -> None:
        table = pd.DataFrame(table).reset_index(drop=True)
        if SET_ID not in table.columns:
            table.insert(0, SET_ID, range(len(table)))
        scores = _score_columns([str(c) for c in table.columns])
        parameters = [
            str(c)
            for c in table.columns
            if str(c) not in RESERVED_COLUMNS and str(c) not in scores
        ]
        if not parameters:
            raise ConfigurationError(
                "A parameter ensemble needs at least one parameter column; the "
                f"table only holds {', '.join(str(c) for c in table.columns)}.",
                item_name="table",
                reason="No parameter column",
            )
        # A stable column order: the identity, the scores, then the parameters.
        ordered = (
            [SET_ID]
            + scores
            + parameters
            + [c for c in RESERVED_COLUMNS if c != SET_ID and c in table.columns]
        )
        self.table: pd.DataFrame = table[ordered]
        self.table[SET_ID] = self.table[SET_ID].astype(int)
        self._scores = scores
        self._parameters = parameters
        self.ranges = dict(ranges or {})
        self.transforms = dict(transforms or {})
        self.name = name

    # --- Shape ---------------------------------------------------------------

    def __len__(self) -> int:
        return len(self.table)

    def __iter__(self) -> Iterator[dict[str, float]]:
        for _, row in self.values.iterrows():
            yield {name: float(row[name]) for name in self._parameters}

    def __getitem__(self, index: int) -> dict[str, float]:
        row = self.values.iloc[index]
        return {name: float(row[name]) for name in self._parameters}

    def __repr__(self) -> str:
        label = f" '{self.name}'" if self.name else ""
        return (
            f"ParameterEnsemble{label}: {len(self)} set(s) of "
            f"{len(self._parameters)} parameter(s)"
        )

    @property
    def parameter_names(self) -> list[str]:
        """The names of the parameters the sets value."""
        return list(self._parameters)

    @property
    def score_columns(self) -> list[str]:
        """The score columns ('score', or 'score1', ... ; empty if unscored)."""
        return list(self._scores)

    @property
    def values(self) -> pd.DataFrame:
        """The parameter values only, as a DataFrame (one row per set)."""
        return self.table[self._parameters]

    @property
    def scores(self) -> pd.Series | pd.DataFrame | None:
        """The selection score(s): a Series, a DataFrame (multi-objective) or None."""
        if not self._scores:
            return None
        if len(self._scores) == 1:
            return self.table[self._scores[0]]
        return self.table[self._scores]

    @property
    def set_ids(self) -> list[int]:
        """The identity of each set, as kept through the selections."""
        return [int(i) for i in self.table[SET_ID]]

    # --- Construction --------------------------------------------------------

    @classmethod
    def coerce(cls, source: Any) -> ParameterEnsemble:
        """Build an ensemble from whatever names one: itself, a CSV, a table.

        Accepts a :class:`ParameterEnsemble` (returned as is), a path to a CSV
        file, a DataFrame, or a list of ``{name: value}`` mappings.
        """
        if isinstance(source, ParameterEnsemble):
            return source
        if isinstance(source, (str, Path)):
            return cls.from_csv(source)
        if isinstance(source, pd.DataFrame):
            return cls(source)
        if isinstance(source, (list, tuple)) and source:
            if all(isinstance(entry, dict) for entry in source):
                return cls(pd.DataFrame(list(source)))
        raise ConfigurationError(
            "The parameter sets must be a ParameterEnsemble, a path to a CSV "
            "file, a DataFrame or a list of {name: value} mappings, not "
            f"{type(source).__name__}.",
            item_name="parameter_sets",
            reason="Invalid parameter sets",
        )

    @classmethod
    def from_csv(cls, path: str | Path, **kwargs: Any) -> ParameterEnsemble:
        """Read the sets from a CSV file (the format of :meth:`to_csv`).

        Parameters
        ----------
        path
            The CSV file: one row per set, one column per parameter, plus the
            optional reserved columns (``set_id``, ``score``, ``source``).
        **kwargs
            Passed to :class:`ParameterEnsemble` (``ranges``, ``name``).
        """
        path = Path(path)
        if not path.is_file():
            raise ConfigurationError(
                f"The parameter sets file '{path}' does not exist.",
                item_name="parameter_sets",
                item_value=str(path),
                reason="File not found",
            )
        table = pd.read_csv(path)
        if table.empty:
            raise DataError(
                f"The parameter sets file '{path}' holds no set.",
                data_type="parameter sets",
                reason="Empty file",
            )
        kwargs.setdefault("name", path.stem)
        return cls(table, **kwargs)

    @classmethod
    def from_results(
        cls,
        results: pd.DataFrame,
        ranges: dict[str, tuple[float, float]] | None = None,
        transforms: dict[str, ParameterTransform] | None = None,
        **selection: Any,
    ) -> ParameterEnsemble:
        """Select the sets to keep out of a calibration results table.

        Parameters
        ----------
        results
            The table of :func:`hydrobricks.trainer.get_results`: a ``score``
            column (or ``score1``, ``score2``, ... for a multi-objective run),
            higher is better, plus one column per calibrated parameter in real
            values.
        ranges
            The ``{name: (min, max)}`` the parameters were sampled in.
        transforms
            The transforms of the parameters not sampled on a linear scale.
        **selection
            Passed to :meth:`select` (``keep``, ``threshold``, ``quantile``,
            ``pareto``, ``dedup_tol``, ``objective``).
        """
        ensemble = cls(results.copy(), ranges=ranges, transforms=transforms)
        return ensemble.select(**selection)

    @classmethod
    def from_sampler(
        cls,
        sampler: Any,
        parameters: ParameterSet | None = None,
        **selection: Any,
    ) -> ParameterEnsemble:
        """Select the sets to keep out of a finished calibration.

        The sampled sets are read through :func:`hydrobricks.trainer.get_results`,
        which maps them back to real parameter values and undoes the sign flip of
        the minimizing algorithms — so the scores here are always skills, higher
        is better, whatever the algorithm.

        Parameters
        ----------
        sampler
            The sampler returned by :func:`hydrobricks.trainer.calibrate`.
        parameters
            The calibrated ParameterSet, to back-transform the values and to
            report the spread against the sampled ranges. Optional: ``calibrate``
            stashes it on the sampler.
        **selection
            Passed to :meth:`select` (``keep``, ``threshold``, ``quantile``,
            ``pareto``, ``dedup_tol``, ``objective``).
        """
        from hydrobricks import trainer

        parameters = trainer._resolve_parameters(sampler, parameters)
        results = trainer.get_results(sampler, parameters)
        names = [str(n) for n in results.columns if not str(n).startswith("score")]
        ranges = parameter_ranges(parameters, names)
        transforms = parameter_transforms(parameters, names)
        return cls.from_results(
            results, ranges=ranges, transforms=transforms, **selection
        )

    @classmethod
    def from_parameter_set(
        cls,
        parameters: ParameterSet,
        names: Sequence[str] | None = None,
    ) -> ParameterEnsemble:
        """A one-set ensemble holding the current values of a ParameterSet.

        Useful to run the reference (e.g. calibrated) set through the same code
        path as the ensemble.

        Parameters
        ----------
        parameters
            The parameter set to read the values from.
        names
            The parameters to carry. Default: the ones the set allows changing,
            or every model parameter when it allows none.
        """
        if names is None:
            names = parameters.allow_changing or [
                str(row["name"])
                for _, row in parameters.get_model_parameters().iterrows()
            ]
        values = {}
        for name in names:
            value = parameters.get(name)
            if isinstance(value, list):
                raise ConfigurationError(
                    f"The parameter '{name}' holds one value per month, which a "
                    "parameter ensemble cannot carry; leave it out.",
                    item_name=name,
                    reason="Monthly parameter in an ensemble",
                )
            values[str(name)] = float(value)
        return cls(pd.DataFrame([values]))

    # --- Selection -----------------------------------------------------------

    def select(
        self,
        keep: int | None = None,
        threshold: float | None = None,
        quantile: float | None = None,
        pareto: bool = False,
        dedup_tol: float = 0.0,
        objective: str | None = None,
    ) -> ParameterEnsemble:
        """The subset of the sets to keep, as a new ensemble.

        The filters apply in this order: the sets the calibration rejected are
        dropped, then ``pareto``, ``threshold``, ``quantile`` and ``dedup_tol``,
        and the survivors are sorted by decreasing score before ``keep``
        truncates them.

        Parameters
        ----------
        keep
            How many sets to keep at most (the best ones). Default: all.
        threshold
            Keep only the sets scoring at least this much (a behavioural
            threshold: the GLUE way of defining an ensemble).
        quantile
            Keep only the sets at or above this quantile of the scores (e.g.
            ``0.99`` for the best percent). Combined with ``threshold``, the
            stricter of the two applies.
        pareto
            Keep the non-dominated front of a multi-objective calibration
            (every score column is maximized). With ``keep``, the front is
            thinned to that many sets, evenly along the first objective.
        dedup_tol
            Drop the sets that repeat one already kept, as a fraction of the
            parameter range (``0.01``: within 1 % of the range on *every*
            parameter), measured in the sampled space (a log-scaled parameter
            in decades). ``0`` (default) drops the exact duplicates only.
        objective
            Which score column to rank and filter on, for a multi-objective
            calibration (e.g. ``'score2'``). Default: the first one.

        Returns
        -------
        ParameterEnsemble
            A new ensemble; this one is left untouched.
        """
        table = self.table
        if self._scores:
            column = objective or self._scores[0]
            if column not in self._scores:
                raise ConfigurationError(
                    f"Unknown objective '{column}'; this ensemble carries "
                    f"{', '.join(self._scores)}.",
                    item_name="objective",
                    item_value=column,
                    reason="Unknown score column",
                )
            scores = pd.to_numeric(table[column], errors="coerce")
            # The calibration scores a rejected set with a large finite penalty.
            valid = scores.notna() & np.isfinite(scores) & (scores > _REJECTED_LIMIT)
            rejected = int((~valid).sum())
            if rejected:
                logger.info(
                    "Ignoring %d parameter set(s) the calibration rejected or "
                    "could not score.",
                    rejected,
                )
            table = table[valid]
            scores = scores[valid]
            if table.empty:
                raise DataError(
                    "Every parameter set of this calibration was rejected or "
                    "unscored; there is no ensemble to select.",
                    data_type="calibration results",
                    reason="No valid parameter set",
                )

            if pareto:
                table = table[self._non_dominated(table)]
                scores = scores.loc[table.index]
            if threshold is not None:
                table = table[scores >= threshold]
                scores = scores.loc[table.index]
                if table.empty:
                    best = float(pd.to_numeric(self.table[column]).max())
                    raise DataError(
                        f"No parameter set reaches the threshold {threshold}; the "
                        f"best score is {best:.3f}."
                        " Lower 'threshold' or calibrate further.",
                        data_type="calibration results",
                        reason="No behavioural parameter set",
                    )
            if quantile is not None:
                if not 0.0 <= quantile < 1.0:
                    raise ConfigurationError(
                        f"The quantile must be in [0, 1), got {quantile}.",
                        item_name="quantile",
                        item_value=quantile,
                        reason="Invalid quantile",
                    )
                table = table[scores >= scores.quantile(quantile)]
                scores = scores.loc[table.index]
            # A stable sort: tied sets then keep their sampling order, so the
            # same calibration always retains the same sets.
            table = table.sort_values(column, ascending=False, kind="stable")
        elif pareto or threshold is not None or quantile is not None:
            raise ConfigurationError(
                "These parameter sets carry no score, so they cannot be "
                "filtered by threshold, quantile or dominance; select them by "
                "'keep' only.",
                item_name="threshold",
                reason="Unscored parameter sets",
            )

        selected = self._like(table)
        selected = selected._deduplicate(dedup_tol)
        if keep is not None:
            if not isinstance(keep, int) or isinstance(keep, bool) or keep < 1:
                raise ConfigurationError(
                    f"'keep' must be a positive number of sets, got {keep!r}.",
                    item_name="keep",
                    item_value=keep,
                    reason="Invalid number of sets",
                )
            if len(selected) > keep:
                if pareto:
                    # Thin the front instead of truncating it: its ends are the
                    # single-objective optima, which is what it is read for.
                    positions = np.linspace(0, len(selected) - 1, keep)
                    table = selected.table.iloc[np.unique(positions.astype(int))]
                else:
                    table = selected.table.iloc[:keep]
                selected = self._like(table)
        selected._warn_if_degenerate()
        return selected

    def _like(self, table: pd.DataFrame) -> ParameterEnsemble:
        """A new ensemble of these sets, with the same ranges and transforms."""
        return ParameterEnsemble(
            table, ranges=self.ranges, name=self.name, transforms=self.transforms
        )

    def _non_dominated(self, table: pd.DataFrame) -> np.ndarray:
        """The mask of the non-dominated rows (every score column maximized)."""
        if len(self._scores) < 2:
            raise ConfigurationError(
                "A Pareto selection needs a multi-objective calibration "
                "(combine='pareto'); these sets carry a single score.",
                item_name="pareto",
                reason="Single objective",
            )
        scores = table[self._scores].to_numpy(dtype=float)
        keep = np.ones(len(scores), dtype=bool)
        for i, point in enumerate(scores):
            if not keep[i]:
                continue
            # Dominated: another set is at least as good everywhere and better
            # somewhere.
            dominated = np.all(scores >= point, axis=1) & np.any(scores > point, axis=1)
            if dominated.any():
                keep[i] = False
        return keep

    def _deduplicate(self, tol: float) -> ParameterEnsemble:
        """Drop the sets that repeat an already kept one (within ``tol``)."""
        if len(self) < 2:
            return self
        if tol <= 0:
            table = self.table.loc[~self.values.duplicated().to_numpy()]
        else:
            values = np.column_stack([self._sampled(name) for name in self._parameters])
            scale = np.array(
                [self._range_of(name) for name in self._parameters], dtype=float
            )
            scale[~np.isfinite(scale) | (scale <= 0)] = 1.0
            kept: list[int] = []
            for i, point in enumerate(values):
                if any(np.all(np.abs(point - values[j]) <= tol * scale) for j in kept):
                    continue
                kept.append(i)
            table = self.table.iloc[kept]
        dropped = len(self) - len(table)
        if dropped:
            logger.info(
                "Dropped %d duplicate parameter set(s)%s.",
                dropped,
                f" (within {tol:g} of the ranges)" if tol > 0 else "",
            )
        return self._like(table)

    def _sampled(self, name: str) -> np.ndarray:
        """A parameter's values in the space it was sampled in."""
        column = pd.to_numeric(self.table[name], errors="coerce")
        return _to_sampled(column.to_numpy(), self.transforms.get(name))

    def _range_of(self, name: str) -> float:
        """The width of a parameter's sampled range, or of its own spread.

        Both in the sampled space (a log-scaled parameter in decades).
        """
        if name in self.ranges:
            low, high = _to_sampled(self.ranges[name], self.transforms.get(name))
            return float(abs(high - low))
        values = self._sampled(name)
        return float(np.nanmax(values) - np.nanmin(values))

    def _warn_if_degenerate(self) -> None:
        """Warn when the retained sets are, for practical purposes, one set."""
        if len(self) < 2 or not self.ranges:
            return
        covered = []
        for name in self._parameters:
            if name not in self.ranges:
                continue
            width = self._range_of(name)
            if not width > 0:
                continue
            values = self._sampled(name)
            covered.append(float(np.nanmax(values) - np.nanmin(values)) / width)
        if covered and max(covered) < _DEGENERATE_SPREAD:
            logger.warning(
                "The %d retained parameter sets are nearly identical: they "
                "cover at most %.2f %% of the parameter ranges. A converging "
                "optimizer (dds, sceua) returns variations of one solution, "
                "not a parameter uncertainty sample; sample with 'mc', 'lhs' "
                "or 'dream' and select on a threshold instead.",
                len(self),
                100 * max(covered),
            )

    # --- Inspection ----------------------------------------------------------

    def spread(self, parameters: ParameterSet | None = None) -> pd.DataFrame:
        """How much of each parameter's range the sets cover.

        Parameters
        ----------
        parameters
            A ParameterSet to read the ranges and scales from, when the ensemble
            does not carry them (e.g. read from a CSV).

        Returns
        -------
        pandas.DataFrame
            One row per parameter: ``min``, ``q05``, ``median``, ``q95``,
            ``max``, ``mean``, ``std`` over the sets (real values), and — when
            the range is known — ``range_covered``, the fraction of the sampled
            range the sets span, measured in the sampled space (a log-scaled
            parameter in decades).
        """
        ranges = {**parameter_ranges(parameters, self._parameters), **self.ranges}
        transforms = {
            **parameter_transforms(parameters, self._parameters),
            **self.transforms,
        }

        rows = {}
        for name in self._parameters:
            column = pd.to_numeric(self.table[name], errors="coerce")
            row = {
                "min": float(column.min()),
                "q05": float(column.quantile(0.05)),
                "median": float(column.median()),
                "q95": float(column.quantile(0.95)),
                "max": float(column.max()),
                "mean": float(column.mean()),
                "std": float(column.std(ddof=0)),
            }
            if name in ranges:
                transform = transforms.get(name)
                low, high = _to_sampled(ranges[name], transform)
                width = float(abs(high - low))
                values = _to_sampled(column.to_numpy(), transform)
                covered = float(np.nanmax(values) - np.nanmin(values))
                row["range_covered"] = covered / width if width > 0 else np.nan
            rows[name] = row
        return pd.DataFrame.from_dict(rows, orient="index")

    def check(self, parameters: ParameterSet, where: str = "parameter_sets") -> None:
        """Validate the sets against a ParameterSet, reporting every problem.

        Checks that every column names a parameter of the model, that no value
        falls outside its allowed range, and that each set satisfies the
        declared constraints.

        Raises
        ------
        ConfigurationError
            Listing every problem found.
        """
        errors: list[str] = []
        for name in self._parameters:
            if not parameters.has(name):
                errors.append(f"{where}: '{name}' is not a parameter of this model.")
        if errors:
            raise ConfigurationError(
                "The parameter sets do not match the model:\n- " + "\n- ".join(errors),
                item_name=where,
                reason="Unknown parameter",
            )

        for name in self._parameters:
            index = parameters._get_parameter_index(name)
            low = parameters.parameters.loc[index, "min"]
            high = parameters.parameters.loc[index, "max"]
            if isinstance(low, list) or isinstance(high, list):
                errors.append(
                    f"{where}.{name}: this parameter holds one value per month; "
                    "an ensemble can only carry scalar parameters."
                )
                continue
            column = pd.to_numeric(self.table[name], errors="coerce")
            if column.isna().any():
                errors.append(
                    f"{where}.{name}: every value must be a number "
                    f"({int(column.isna().sum())} are not)."
                )
                continue
            if low is not None and (column < low).any():
                errors.append(
                    f"{where}.{name}: {float(column.min()):g} is below the "
                    f"minimum ({low}); widen the range in the 'parameters' "
                    "section or fix the sets."
                )
            if high is not None and (column > high).any():
                errors.append(
                    f"{where}.{name}: {float(column.max()):g} is above the "
                    f"maximum ({high}); widen the range in the 'parameters' "
                    "section or fix the sets."
                )
        if errors:
            raise ConfigurationError(
                "The parameter sets are not usable:\n- " + "\n- ".join(errors),
                item_name=where,
                reason="Invalid parameter values",
            )

    # --- Output --------------------------------------------------------------

    def to_csv(self, path: str | Path, float_format: str | None = "%.8g") -> Path:
        """Write the sets to a CSV file (the format :meth:`from_csv` reads).

        Parameters
        ----------
        path
            The file to write. Its parent directories are created.
        float_format
            The number format, as pandas takes it.

        Returns
        -------
        pathlib.Path
            The file written.
        """
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.table.to_csv(path, index=False, float_format=float_format)
        return path


# --- Running the ensemble -----------------------------------------------------


@dataclass
class EnsembleRun:
    """What running an ensemble produced: the series, the scores, the bands.

    Attributes
    ----------
    ensemble
        The sets that actually ran (the skipped ones excluded).
    discharge
        The simulated outlet discharge, one column per ``set_id``, indexed by
        date. ``None`` when the run was asked not to keep the series.
    scores
        One row per ``set_id``, with a ``(period, transform, metric)`` column
        MultiIndex. ``None`` without observations.
    skipped
        The sets that did not run, with the reason (constraints, range, or the
        error the model raised): columns ``set_id`` and ``reason``.
    """

    ensemble: ParameterEnsemble
    discharge: pd.DataFrame | None = None
    scores: pd.DataFrame | None = None
    skipped: pd.DataFrame = field(
        default_factory=lambda: pd.DataFrame(columns=[SET_ID, "reason"])
    )

    def __len__(self) -> int:
        return len(self.ensemble)

    def __repr__(self) -> str:
        skipped = f", {len(self.skipped)} skipped" if len(self.skipped) else ""
        return f"EnsembleRun: {len(self)} set(s){skipped}"

    def quantiles(self, q: Sequence[float] = (0.05, 0.5, 0.95)) -> pd.DataFrame:
        """The discharge quantiles across the sets, as an uncertainty band.

        Parameters
        ----------
        q
            The quantiles to compute (0-1). Default: the 5th, 50th and 95th
            percentiles.

        Returns
        -------
        pandas.DataFrame
            One row per time step, one column per quantile (named ``q05``,
            ``q50``, ...), plus ``mean``.
        """
        self._require_discharge("quantiles")
        out = {}
        for value in q:
            if not 0.0 <= value <= 1.0:
                raise ConfigurationError(
                    f"The quantiles must be in [0, 1], got {value}.",
                    item_name="q",
                    item_value=value,
                    reason="Invalid quantile",
                )
            out[f"q{round(100 * value):02d}"] = self.discharge.quantile(value, axis=1)
        out["mean"] = self.discharge.mean(axis=1)
        return pd.DataFrame(out)

    def coverage(
        self,
        observations: DischargeObservations,
        periods: Periods | None = None,
        lower: float = 0.05,
        upper: float = 0.95,
    ) -> pd.DataFrame:
        """How often the observed discharge falls inside the ensemble band.

        The numbers an uncertainty band is judged on: the share of the
        observations it contains (the closer to its nominal ``upper - lower``
        the better calibrated it is), on which side it misses, and how wide it
        had to be to get there. A band built from the parameters alone ignores
        the forcing, observation and structural errors, so it usually holds
        well under its nominal share.

        The observations are matched to the simulation by date; the days
        without an observation (gaps, a record starting later) are left out.

        Parameters
        ----------
        observations
            The observed discharge, as evaluated elsewhere.
        periods
            Report per declared period. Default: over the whole simulation.
        lower, upper
            The quantiles bounding the band.

        Returns
        -------
        pandas.DataFrame
            One row per period, with:

            - ``nominal``: the share the band should contain: ``upper -
              lower``, or for the envelope of the sets (``lower=0, upper=1``)
              ``(n - 1) / (n + 1)`` for ``n`` sets - the chance that a new
              member falls between the extremes of ``n`` others (0.82 for 10
              sets, not 1);
            - ``coverage``: the share of the observations inside the band;
            - ``below`` / ``above``: the share under it (the model too high)
              and over it (the model too low);
            - ``band_width``: its mean width, in the units of the discharge;
            - ``relative_width``: that width over the mean observed discharge,
              comparable between catchments;
            - ``interval_score``: the mean interval score (Gneiting and
              Raftery, 2007) - the band width plus, for every observation
              outside it, its distance to the band divided by the tail share
              (``lower``, ``1 - upper``, or ``1 / (n + 1)`` for an envelope
              edge). Lower is better. It weighs width against misses, so a band
              cannot score well just by being wide (``coverage``) or narrow
              (``band_width``); ``relative_interval_score`` is it over the mean
              observed discharge;
            - ``coverage_high`` / ``coverage_low``: the coverage of the high
              flows (observations above their 90th percentile in the period)
              and of the low flows (below their 10th), where a band usually
              fails first;
            - ``n``: the observations compared.
        """
        self._require_discharge("coverage")
        if not 0.0 <= lower < upper <= 1.0:
            raise ConfigurationError(
                f"The band needs 0 <= lower < upper <= 1, got {lower} and {upper}.",
                item_name="lower, upper",
                reason="Invalid band",
            )
        time = pd.DatetimeIndex(self.discharge.index)
        low = self.discharge.quantile(lower, axis=1)
        high = self.discharge.quantile(upper, axis=1)
        observed = _observed_series(observations).reindex(time)
        tails = _tail_shares(lower, upper, self.discharge.shape[1])

        spans = {"simulation": None}
        if periods is not None:
            spans = dict(periods.defined_periods())

        rows = {}
        for name, period in spans.items():
            if period is None:
                mask = np.ones(len(time), dtype=bool)
            else:
                mask = period.mask(time)
            rows[name] = _coverage_row(observed[mask], low[mask], high[mask], tails)
        return pd.DataFrame.from_dict(rows, orient="index")

    def plot(
        self,
        observations: DischargeObservations | None = None,
        period: Any = None,
        periods: Periods | None = None,
        lower: float = 0.05,
        upper: float = 0.95,
        median: bool = True,
        best: bool = True,
        log: bool = False,
        ax: Any = None,
        path: str | Path | None = None,
        title: str | None = None,
    ) -> Any:
        """Plot the uncertainty band, with the observations it should contain.

        The band spans the ``lower`` to ``upper`` quantiles of the discharge
        across the sets. The median and the best set (the highest selection
        score, when the sets carry a single one) are drawn over it, and the
        observations on top, with the share of them inside the band in the
        legend - the number :meth:`coverage` reports.

        Parameters
        ----------
        observations
            The observed discharge to draw (and to count inside the band).
        period
            The window to draw: a period name declared in ``periods`` (e.g.
            ``'validation'``), a :class:`~hydrobricks.periods.Period` or a
            ``(start, end)`` pair. Default: the whole simulation (a long span
            of daily values is hard to read; prefer a period).
        periods
            The declared periods, to resolve a period name.
        lower, upper
            The quantiles bounding the band.
        median
            Draw the median of the sets.
        best
            Draw the set with the best selection score, when there is one.
        log
            Use a logarithmic discharge axis (to see the low flows).
        ax
            The matplotlib axes to draw on. Default: a new figure.
        path
            Save the figure to this file (format from the extension).
        title
            The title. Default: the ensemble name and the period.

        Returns
        -------
        matplotlib.axes.Axes
            The axes drawn on.
        """
        from hydrobricks._optional import plt
        from hydrobricks.plotter import _check_matplotlib

        _check_matplotlib("EnsembleRun.plot")
        self._require_discharge("plot")
        if not 0.0 <= lower < upper <= 1.0:
            raise ConfigurationError(
                f"The band needs 0 <= lower < upper <= 1, got {lower} and {upper}.",
                item_name="lower, upper",
                reason="Invalid band",
            )

        time = pd.DatetimeIndex(self.discharge.index)
        window, label = _plot_window(time, period, periods)
        discharge = self.discharge.loc[window]
        dates = discharge.index
        if not len(dates):
            raise DataError(
                f"The ensemble has no time step in the {label} period.",
                data_type="discharge",
                reason="Empty plotting window",
            )
        low = discharge.quantile(lower, axis=1)
        high = discharge.quantile(upper, axis=1)

        if ax is None:
            _, ax = plt.subplots(figsize=(11, 4.5))
        if (lower, upper) == (0.0, 1.0):
            band_label = f"envelope of the {discharge.shape[1]} sets"
        else:
            band_label = (
                f"{100 * lower:g}-{100 * upper:g} % band ({discharge.shape[1]} sets)"
            )
        ax.fill_between(
            dates,
            low,
            high,
            color="tab:blue",
            alpha=0.3,
            linewidth=0,
            label=band_label,
        )
        if median:
            ax.plot(
                dates,
                discharge.median(axis=1),
                color="tab:blue",
                linewidth=1.0,
                label="median",
            )
        best_id = self._best_set_id() if best else None
        if best_id is not None:
            ax.plot(
                dates,
                discharge[best_id],
                color="tab:orange",
                linewidth=1.0,
                label=f"best set ({best_id})",
            )
        if observations is not None:
            observed = _observed_series(observations).reindex(dates)
            valid = observed.notna()
            inside = (observed[valid] >= low[valid]) & (observed[valid] <= high[valid])
            obs_label = "observed"
            if valid.any():
                obs_label += f" ({100 * inside.mean():.0f} % inside the band)"
            ax.plot(dates, observed, color="black", linewidth=0.8, label=obs_label)

        if log:
            ax.set_yscale("log")
        else:
            ax.set_ylim(bottom=0)
        ax.set_xlim(dates[0], dates[-1])
        ax.set_ylabel("discharge (mm/day)")
        if title is None:
            title = f"{self.ensemble.name or 'Parameter ensemble'} - {label}"
        # The legend sits in a row above the axes: inside, it would hide the
        # peaks, which is where a band is usually judged.
        ax.set_title(title, pad=24)
        ax.legend(
            loc="lower left",
            bbox_to_anchor=(0.0, 1.0),
            ncol=4,
            frameon=False,
            fontsize="small",
        )
        if path is not None:
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            ax.figure.savefig(path, dpi=150, bbox_inches="tight")
        return ax

    def _best_set_id(self) -> int | None:
        """The set with the best single selection score, or None."""
        scores = self.ensemble.scores
        if not isinstance(scores, pd.Series) or scores.isna().all():
            return None
        return int(self.ensemble.table.loc[scores.idxmax(), SET_ID])

    def score_summary(self) -> pd.DataFrame:
        """The spread of the scores over the sets.

        Returns
        -------
        pandas.DataFrame
            One row per ``(period, transform, metric)``, with ``min``, ``q05``,
            ``median``, ``q95``, ``max``, ``mean`` and ``std`` over the sets.
        """
        if self.scores is None:
            raise DataError(
                "This ensemble run was not scored (no observations were given).",
                data_type="ensemble scores",
                reason="No scores",
            )
        summary = self.scores.describe(percentiles=[0.05, 0.5, 0.95]).T
        summary = summary.rename(columns={"5%": "q05", "50%": "median", "95%": "q95"})
        return summary[["min", "q05", "median", "q95", "max", "mean", "std"]]

    def scores_long(self) -> pd.DataFrame:
        """The scores as a tidy table: one row per set, period, transform, metric."""
        if self.scores is None:
            raise DataError(
                "This ensemble run was not scored (no observations were given).",
                data_type="ensemble scores",
                reason="No scores",
            )
        rows = []
        for set_id, row in self.scores.iterrows():
            for (period, transform, metric), score in row.items():
                rows.append(
                    {
                        SET_ID: int(set_id),
                        "period": period,
                        "transform": transform,
                        "metric": metric,
                        "score": float(score),
                    }
                )
        return pd.DataFrame(rows)

    def to_csv(self, directory: str | Path) -> dict[str, Path]:
        """Write everything the run produced to a directory.

        Writes ``parameter_sets.csv`` (the sets that ran), and when available
        ``discharge.csv`` (one column per set), ``quantiles.csv`` (the band),
        ``scores.csv`` (tidy, one row per set and metric) and ``skipped.csv``.

        Returns
        -------
        dict
            The files written, by name.
        """
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        written = {
            "parameter_sets": self.ensemble.to_csv(directory / "parameter_sets.csv")
        }
        if self.discharge is not None:
            self.discharge.to_csv(directory / "discharge.csv", index_label="date")
            written["discharge"] = directory / "discharge.csv"
            self.quantiles().to_csv(directory / "quantiles.csv", index_label="date")
            written["quantiles"] = directory / "quantiles.csv"
        if self.scores is not None:
            self.scores_long().to_csv(directory / "scores.csv", index=False)
            written["scores"] = directory / "scores.csv"
        if len(self.skipped):
            self.skipped.to_csv(directory / "skipped.csv", index=False)
            written["skipped"] = directory / "skipped.csv"
        return written

    def _require_discharge(self, what: str) -> None:
        if self.discharge is None or self.discharge.empty:
            raise DataError(
                f"The simulated series were not kept, so the {what} cannot be "
                "computed; run the ensemble with keep_discharge=True.",
                data_type="ensemble discharge",
                reason="Series not kept",
            )


def run_ensemble(
    model: Model,
    parameters: ParameterSet,
    ensemble: Any,
    forcing: Forcing | None = None,
    observations: DischargeObservations | None = None,
    periods: Periods | None = None,
    metrics: Sequence[str] = ("kge_2012",),
    transform: Any = None,
    keep_discharge: bool = True,
    check: bool = True,
    dump_outputs: str | Path | None = None,
    on_done: Callable[[int, int, str | None], None] | None = None,
    workers: int = 1,
    setup_factory: Callable[[], tuple] | None = None,
) -> EnsembleRun:
    """Run a model once per parameter set of an ensemble.

    The model is **not** set up again: it is reset between the runs, like during
    a calibration, so the N runs cost N simulations and nothing else. The
    parameter values of ``parameters`` are restored when the function returns.

    With ``workers > 1`` the sets are shared out between threads, each running
    its own model (the simulation itself releases the GIL, so the threads run
    the models side by side). A model cannot run two sets at once, so the extra
    ``workers - 1`` models come from ``setup_factory``; they are built one after
    the other before any set runs. The result does not depend on ``workers``:
    the sets are reported in the order of the ensemble whichever thread ran
    them.

    Parameters
    ----------
    model
        A model that has been ``setup()``, typically over the full simulation
        span so every declared period can be scored.
    parameters
        The parameter set of that model. Each ensemble set is applied to it in
        turn; its parameters not in the ensemble keep their value.
    ensemble
        The sets to run: a :class:`ParameterEnsemble`, a path to a CSV file, a
        DataFrame or a list of ``{name: value}`` mappings.
    forcing
        The forcing. Needed when the model has none attached yet, and when one
        of the ensemble parameters feeds the forcing spatialization (a
        ``data`` parameter, e.g. a precipitation correction factor): the
        spatialization is then replayed for every set.
    observations
        The observed discharge to score each set against. Without it the run
        returns the series only.
    periods
        The periods to score on (``evaluate_periods``). Required to score.
    metrics
        The metric names to compute per set and period.
    transform
        A discharge transformation (or a list of them) applied before the
        metrics, as in :func:`~hydrobricks.periods.evaluate_periods`.
    keep_discharge
        Whether to keep every simulated series (for the bands). A long period
        times many sets is a lot of memory; with ``False`` only the scores are
        returned.
    check
        Validate the sets against the parameter set first (names, ranges).
    dump_outputs
        A directory to dump the full model outputs of every set into
        (``<dir>/set_<id>/``). Off by default: it writes one NetCDF file per
        set.
    on_done
        Called with ``(position, set_id, reason or None)`` as each set
        finishes, for progress reporting. With several workers the calls come
        from the worker threads (one at a time) and in the order the sets
        finish.
    workers
        The number of sets run at the same time (default 1). Each worker holds
        a full model in memory. Capped at the number of sets.
    setup_factory
        Required when ``workers > 1``: a callable taking no argument and
        returning a new, independent ``(model, parameters, forcing)`` triple,
        with the model set up exactly as ``model`` is (same structure, same
        span). ``forcing`` may be ``None`` when the model already has its
        forcing attached. The values of ``parameters`` are copied onto each
        new parameter set, so the factory need not reproduce them. For a
        project, :meth:`Project.run_ensemble
        <hydrobricks.project.Project.run_ensemble>` provides it.

    Returns
    -------
    EnsembleRun
        The series, the scores and the sets that were skipped.
    """
    ensemble = ParameterEnsemble.coerce(ensemble)
    if check:
        ensemble.check(parameters)
    if observations is not None and periods is None:
        raise ConfigurationError(
            "Scoring an ensemble needs the periods to score on; pass "
            "periods= (or drop observations= to only simulate).",
            item_name="periods",
            reason="Missing periods",
        )
    workers = _check_workers(workers, setup_factory)
    workers = min(workers, len(ensemble))

    # A parameter that feeds the forcing spatialization changes the forcing
    # itself, so it must be replayed per set - exactly as during a calibration.
    forcing_parameters = [
        name for name in ensemble.parameter_names if parameters.is_for_forcing(name)
    ]
    respatialize = bool(forcing_parameters)

    # The caller's values are restored at the end: the ensemble is an analysis,
    # not a change of the project's parameters.
    saved = parameters.parameters["value"].copy()
    saved_allow_changing = list(parameters.allow_changing)

    bundles = [_Bundle(model, parameters, forcing)]
    for _ in range(workers - 1):
        bundles.append(_Bundle.from_factory(setup_factory, parameters))
    for bundle in bundles:
        bundle.prepare(forcing_parameters)

    context = _RunContext(
        respatialize=respatialize,
        observations=observations,
        periods=periods,
        metrics=metrics,
        transform=transform if isinstance(transform, list) else [transform],
        keep_discharge=keep_discharge,
        dump_outputs=dump_outputs,
    )
    jobs = list(enumerate(zip(ensemble.set_ids, ensemble)))
    try:
        if workers == 1:
            results = {}
            for position, (set_id, values) in jobs:
                results[position] = context.run_set(bundles[0], set_id, values)
                if on_done is not None:
                    on_done(position, set_id, results[position].reason)
        else:
            results = _run_threaded(bundles, jobs, context, on_done)
    finally:
        parameters.parameters["value"] = saved
        parameters.allow_changing = saved_allow_changing

    return _assemble(ensemble, jobs, results)


def _observed_series(observations: Any) -> pd.Series:
    """The observed outlet discharge as a date-indexed series (one per date)."""
    series = pd.Series(
        np.asarray(observations.data[0], dtype=float),
        index=pd.DatetimeIndex(observations.time),
    )
    return series[~series.index.duplicated()]


def _tail_shares(lower: float, upper: float, n_sets: int) -> tuple[float, float]:
    """The share of a band's distribution left out below and above it.

    ``lower`` and ``1 - upper`` for a quantile band. An edge at 0 or 1 is an
    extreme of the sets, which a new member passes with a chance of
    ``1 / (n + 1)``: the envelope of ``n`` sets holds ``(n - 1) / (n + 1)``.
    """
    edge = 1.0 / (n_sets + 1)
    return (lower if lower > 0 else edge, 1.0 - upper if upper < 1 else edge)


def _coverage_row(
    observed: pd.Series,
    low: pd.Series,
    high: pd.Series,
    tails: tuple[float, float],
) -> dict:
    """The coverage figures of one window (see EnsembleRun.coverage)."""
    valid = observed.notna().to_numpy()
    obs = observed.to_numpy()[valid]
    low = low.to_numpy()[valid]
    high = high.to_numpy()[valid]
    nominal = 1.0 - tails[0] - tails[1]
    if not len(obs):
        return {
            "nominal": nominal,
            "coverage": np.nan,
            "below": np.nan,
            "above": np.nan,
            "band_width": np.nan,
            "relative_width": np.nan,
            "interval_score": np.nan,
            "relative_interval_score": np.nan,
            "coverage_high": np.nan,
            "coverage_low": np.nan,
            "n": 0,
        }
    inside = (obs >= low) & (obs <= high)
    widths = high - low
    width = float(np.mean(widths))
    # Gneiting & Raftery (2007), eq. 43, with one tail share per side so that
    # asymmetric bands and envelope edges are scored consistently.
    score = float(
        np.mean(
            widths
            + np.maximum(low - obs, 0.0) / tails[0]
            + np.maximum(obs - high, 0.0) / tails[1]
        )
    )
    mean_obs = float(np.mean(obs))
    flows_high = obs > np.quantile(obs, 0.9)
    flows_low = obs < np.quantile(obs, 0.1)
    return {
        "nominal": nominal,
        "coverage": float(inside.mean()),
        "below": float((obs < low).mean()),
        "above": float((obs > high).mean()),
        "band_width": width,
        "relative_width": width / mean_obs if mean_obs > 0 else np.nan,
        "interval_score": score,
        "relative_interval_score": score / mean_obs if mean_obs > 0 else np.nan,
        "coverage_high": (
            float(inside[flows_high].mean()) if flows_high.any() else np.nan
        ),
        "coverage_low": float(inside[flows_low].mean()) if flows_low.any() else np.nan,
        "n": int(len(obs)),
    }


def _plot_window(
    time: pd.DatetimeIndex, period: Any, periods: Periods | None
) -> tuple[np.ndarray, str]:
    """The mask of the time steps to plot, and the label of the window."""
    from hydrobricks.periods import Period

    if period is None:
        return np.ones(len(time), dtype=bool), "simulation"
    if isinstance(period, str):
        declared = periods.defined_periods() if periods is not None else {}
        if period not in declared:
            known = ", ".join(declared) or "none (pass periods=)"
            raise ConfigurationError(
                f"Unknown period '{period}'. Declared periods: {known}.",
                item_name="period",
                item_value=period,
                reason="Unknown period name",
            )
        return declared[period].mask(time), period
    span = Period.coerce(period)
    start, end = span.bounds
    return span.mask(time), f"{start} to {end}"


def _check_workers(workers: Any, setup_factory: Callable | None) -> int:
    """The number of workers, validated against the means to build them."""
    if (
        isinstance(workers, bool)
        or not isinstance(workers, (int, np.integer))
        or workers < 1
    ):
        raise ConfigurationError(
            f"workers must be a positive integer, got {workers!r}.",
            item_name="workers",
            item_value=workers,
            reason="Invalid number of workers",
        )
    if workers > 1 and setup_factory is None:
        raise ConfigurationError(
            "Running an ensemble on several workers needs one model per worker: "
            "pass setup_factory= (a callable returning a new (model, parameters, "
            "forcing) triple), or use Project.run_ensemble, which builds them.",
            item_name="setup_factory",
            reason="Missing setup factory",
        )
    return int(workers)


@dataclass
class _Bundle:
    """One model with its own parameter set and forcing: what a worker runs."""

    model: Any
    parameters: Any
    forcing: Any = None

    @classmethod
    def from_factory(cls, setup_factory: Callable, reference: Any) -> _Bundle:
        """A worker's bundle, built by the factory and synced with the reference.

        The parameter values are copied from the reference set so that every
        parameter left out of the ensemble has the same value in every worker
        (e.g. after a calibration changed them).
        """
        built = setup_factory()
        if not isinstance(built, (tuple, list)) or len(built) != 3:
            raise ConfigurationError(
                "setup_factory must return a (model, parameters, forcing) triple.",
                item_name="setup_factory",
                reason="Invalid factory return value",
            )
        model, parameters, forcing = built
        if model is None or parameters is None:
            raise ConfigurationError(
                "setup_factory returned no model or no parameter set.",
                item_name="setup_factory",
                reason="Invalid factory return value",
            )
        names = list(reference.parameters["name"])
        if list(parameters.parameters["name"]) != names:
            raise ConfigurationError(
                "The parameter set built by setup_factory does not hold the same "
                "parameters as the one given to run_ensemble; the factory must "
                "build the same model.",
                item_name="setup_factory",
                reason="Mismatching parameter sets",
            )
        parameters.parameters["value"] = (
            reference.parameters["value"].copy().set_axis(parameters.parameters.index)
        )
        return cls(model, parameters, forcing)

    def prepare(self, forcing_parameters: list[str]) -> None:
        """Attach the forcing and tell it which operations to replay per set."""
        if forcing_parameters and self.forcing is None:
            raise ConfigurationError(
                "The ensemble varies a forcing parameter, so the forcing must be "
                "given to be spatialized again for every set.",
                item_name="forcing",
                reason="Missing forcing",
            )
        if self.forcing is not None:
            if not self.forcing.is_initialized():
                self.forcing.apply_operations(self.parameters)
            if not forcing_parameters:
                # Attached once, then reused by every run (no copy per set).
                self.model.set_forcing(self.forcing)
        if forcing_parameters:
            # What tells the forcing which operations to replay (the ones whose
            # correction factor is one of the parameters that vary here).
            self.parameters.allow_changing = list(forcing_parameters)


@dataclass
class _SetResult:
    """What one parameter set produced (or why it could not run)."""

    reason: str | None = None
    time: Any = None
    discharge: np.ndarray | None = None
    scores: pd.Series | None = None


# NetCDF-C is not thread-safe: the outputs of two workers are never written at
# the same time.
_DUMP_LOCK = threading.Lock()


@dataclass
class _RunContext:
    """What every set is run and scored with, shared by all the workers."""

    respatialize: bool
    observations: Any
    periods: Any
    metrics: Sequence[str]
    transform: list
    keep_discharge: bool
    dump_outputs: str | Path | None

    def run_set(self, bundle: _Bundle, set_id: int, values: dict) -> _SetResult:
        """Apply one set to a bundle, run it and score it."""
        from hydrobricks.periods import evaluate_periods

        reason = _apply_set(bundle.parameters, values)
        if reason is None:
            try:
                run_model_once(
                    bundle.model,
                    bundle.parameters,
                    bundle.forcing if self.respatialize else None,
                    respatialize=self.respatialize,
                )
            except Exception as err:  # noqa: BLE001 - one bad set, not all
                reason = _error_reason(err)
        if reason is not None:
            return _SetResult(reason=reason)

        model = bundle.model
        result = _SetResult(time=model.get_recorded_time())
        if self.keep_discharge:
            result.discharge = np.asarray(model.get_outlet_discharge(), dtype=float)
        if self.observations is not None:
            table = evaluate_periods(
                model,
                self.observations,
                self.periods,
                metrics=self.metrics,
                transform=self.transform,
            )
            result.scores = _flatten_scores(table)
        if self.dump_outputs is not None:
            target = Path(self.dump_outputs) / f"set_{set_id:04d}"
            target.mkdir(parents=True, exist_ok=True)
            with _DUMP_LOCK:
                model.dump_outputs(str(target))
        return result


def _run_threaded(
    bundles: list[_Bundle],
    jobs: list,
    context: _RunContext,
    on_done: Callable | None,
) -> dict[int, _SetResult]:
    """Share the sets out between one thread per bundle.

    Each thread takes the next set as soon as it is free, so a slow set does not
    hold the others back. A failure outside a set (e.g. in ``on_done``) stops
    every thread and is raised once they have stopped.
    """
    pending = iter(jobs)
    lock = threading.Lock()
    stop = threading.Event()
    results: dict[int, _SetResult] = {}

    def work(bundle: _Bundle) -> None:
        while not stop.is_set():
            with lock:
                job = next(pending, None)
            if job is None:
                return
            position, (set_id, values) = job
            try:
                result = context.run_set(bundle, set_id, values)
                with lock:
                    results[position] = result
                    if on_done is not None:
                        on_done(position, set_id, result.reason)
            except BaseException:
                stop.set()
                raise

    with ThreadPoolExecutor(
        max_workers=len(bundles), thread_name_prefix="hydrobricks-ensemble"
    ) as pool:
        futures = [pool.submit(work, bundle) for bundle in bundles]
    for future in futures:
        future.result()  # re-raises the first failure of that thread
    return results


def _assemble(
    ensemble: ParameterEnsemble, jobs: list, results: dict[int, _SetResult]
) -> EnsembleRun:
    """The ensemble run, in the order of the ensemble whatever ran each set."""
    series: dict[int, np.ndarray] = {}
    score_rows: dict[int, pd.Series] = {}
    skipped: list[dict] = []
    time: pd.DatetimeIndex | None = None
    ran = []
    for position, (set_id, _) in jobs:
        result = results[position]
        if result.reason is not None:
            logger.warning("Skipped parameter set %d: %s", set_id, result.reason)
            skipped.append({SET_ID: set_id, "reason": result.reason})
            continue
        ran.append(set_id)
        if time is None:
            time = pd.DatetimeIndex(result.time)
        if result.discharge is not None:
            series[set_id] = result.discharge
        if result.scores is not None:
            score_rows[set_id] = result.scores

    if not ran:
        raise DataError(
            f"None of the {len(ensemble)} parameter sets could be run; see the "
            "skipped reasons above.",
            data_type="parameter sets",
            reason="No set could be run",
        )

    table = ensemble.table[ensemble.table[SET_ID].isin(ran)]
    discharge = None
    if series:
        discharge = pd.DataFrame(series, index=time)
        discharge.columns.name = SET_ID
    scores = None
    if score_rows:
        scores = pd.DataFrame(score_rows).T
        scores.index.name = SET_ID
        scores.columns.names = ["period", "transform", "metric"]

    return EnsembleRun(
        ensemble=ensemble._like(table),
        discharge=discharge,
        scores=scores,
        skipped=pd.DataFrame(skipped, columns=[SET_ID, "reason"]),
    )


def _apply_set(parameters: ParameterSet, values: dict) -> str | None:
    """Apply one set; the reason it cannot be used, or None when it can.

    The range is not checked while setting (as during a calibration) so an
    unusable set is reported rather than raising halfway through the ensemble.
    """
    try:
        parameters.set_values(values, check_range=False)
    except Exception as err:  # noqa: BLE001 - reported per set
        return _error_reason(err)
    if not parameters.range_satisfied():
        return "a parameter value is outside its allowed range"
    if not parameters.constraints_satisfied():
        return "the parameter constraints are not satisfied"
    return None


def _error_reason(err: BaseException) -> str:
    """The message of an exception (args[0] for the hydrobricks ones)."""
    message = err.args[0] if getattr(err, "args", None) else str(err)
    return f"{type(err).__name__}: {message}"


def _flatten_scores(table: pd.DataFrame) -> pd.Series:
    """An evaluate_periods table as a (period, transform, metric) Series.

    Built by hand rather than with DataFrame.stack: stacking several column
    levels at once changed semantics across pandas 2.x/3.x, and this is the
    shape the records and the aggregation rely on.
    """
    keys = [
        (str(period), str(transform), str(metric))
        for period in table.index
        for transform, metric in table.columns
    ]
    values = [
        float(table.loc[period, (transform, metric)])
        for period in table.index
        for transform, metric in table.columns
    ]
    return pd.Series(
        values,
        index=pd.MultiIndex.from_tuples(keys, names=["period", "transform", "metric"]),
        dtype=float,
    )
