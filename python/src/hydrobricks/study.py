"""Compare model settings across a matrix of variants (multi-* studies).

A *study file* declares a whole comparison experiment as data: a ``base``
project configuration (see :mod:`hydrobricks.project`) plus a GitHub-Actions
style ``matrix`` whose dimensions are crossed into independent *jobs* — one
calibration + assessment per combination. Any configuration key can be a
dimension (catchments, models, objectives, transforms, algorithms, forcing
datasets, ...), which makes the formulation generic::

    name: my-study
    output: results            # study directory: jobs/, results/, cache/

    base:                      # a project config skeleton (shared settings)
      periods:
        calibration: [1981-01-01, 2000-12-31]
        validation: [2001-01-01, 2020-12-31]
        spinup: 4y
      forcing: { ...shared defaults... }
      calibration: {algorithm: dds, repetitions: 300}

    variants:                  # named config patches, per dimension
      catchment:
        appenzell: {hydro_units: {...}, forcing: {...}, observations: {...}}
        stgallen:  {...}
      model:
        socont2: {model: {name: socont, options: {soil_storage_nb: 2}},
                  calibration: {parameters: [a_snow, A, k_slow_1]}}
        gr4j:    {model: {name: gr4j},
                  calibration: {parameters: [X1, X2, X3, X4, Kf, Cn]}}

    matrix:
      catchment: [appenzell, stgallen]
      model: [socont2, gr4j]
      objective: [kge_2012, kge_np]      # shorthand -> calibration.objective
      transform: [none, "power(0.2)"]    # shorthand -> calibration.transform
      exclude:                           # remove combos (partial match)
        - {model: gr4j, transform: "power(0.2)"}
      include:                           # append extra combos (all dims given)
        - {catchment: appenzell, model: socont2,
           objective: nse, transform: none}

    evaluation:                # cross-assessment of every finished job
      metrics: [kge_2012, kge_np, nse]
      transforms: [none, "power(0.2)"]

How a matrix value is applied to the base config, for a dimension ``d`` with
value ``v``:

1. If the dimension has ``variants`` — ``v`` names a patch,
   ``variants.d.v``, deep-merged onto the config.
2. Else if ``d`` contains a dot — it is a config path set to ``v``
   (e.g. ``calibration.algorithm: [dds, mc]``).
3. Else if ``d`` is a shorthand — ``objective`` (``calibration.objective``)
   or ``transform`` (``calibration.transform``).

``exclude`` entries remove every combination matching all their items;
``include`` entries (which must value every dimension) are appended after the
exclusions, so they can re-add or extend the grid.

A job whose ``calibration.repetitions`` is 0 is not calibrated: it is run with
the parameter values of its configuration and assessed like the others (e.g. a
model with its published default parameters next to its calibrated versions).
Its record then carries no algorithm, a calibration time of 0, and the values of
the ``calibration.parameters`` as its ``best_parameters``.

Each job gets its own ``output`` (``<study output>/jobs/<job id>``) and shares
the study cache (``<study output>/cache``) so identical expensive steps
(e.g. regridding the same catchment for two models) run once. Results are
idempotent JSON records under ``<study output>/results/`` — a finished job is
skipped on re-run — and :meth:`Study.assess` aggregates them into a tidy
table (``results/scores.csv``).

A job whose configuration carries an ``ensemble`` section (see
:mod:`hydrobricks.project`) also runs its parameter ensemble: it keeps the
behavioural sets of its own calibration, runs them all, and records the score
of every set. :meth:`Study.assess_ensemble` aggregates those into
``results/ensemble_scores.csv`` and :meth:`Study.band` turns them into a
score band per matrix cell, which is how two formulations with close best
scores are told apart::

    base:
      ensemble: {threshold: 0.7, keep: 50, dedup_tol: 0.01}

Jobs are independent, so they parallelize at the process level through the
CLI (``hydrobricks study run <file> <job_id>``): one job per process, e.g.
with GNU parallel, PowerShell ``Start-Job`` or a SLURM job array.
"""

from __future__ import annotations

import copy
import itertools
import json
import logging
import os
import re
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from hydrobricks._exceptions import ConfigurationError, HydroBricksError

logger = logging.getLogger(__name__)

_TOP_LEVEL_KEYS = {"name", "output", "base", "variants", "matrix", "evaluation"}
_MATRIX_CONTROL_KEYS = {"include", "exclude"}
# Columns of the assess() table that a matrix dimension may not shadow.
_RESERVED_DIMENSIONS = {
    "job_id",
    "period",
    "eval_transform",
    "eval_metric",
    "score",
    "calibration_score",
    "calibration_seconds",
    "model_runs",
}
_SHORTHANDS = {
    "objective": "calibration.objective",
    "transform": "calibration.transform",
}


def _quantile_aggregator(q: float) -> Callable[[pd.Series], float]:
    """A quantile function named 'q05', so pivot_table labels the column."""

    def aggregator(values: pd.Series) -> float:
        return float(values.quantile(q))

    aggregator.__name__ = f"q{round(100 * q):02d}"
    return aggregator


def _deep_merge(base: dict, patch: dict) -> dict:
    """A new dict: ``patch`` merged onto ``base`` (dicts recursively)."""
    out = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _set_dotted(config: dict, path: str, value: Any) -> None:
    """Set a dotted path (e.g. 'calibration.objective') in a nested dict."""
    keys = path.split(".")
    node = config
    for key in keys[:-1]:
        child = node.get(key)
        if not isinstance(child, dict):
            child = {}
            node[key] = child
        node = child
    node[keys[-1]] = value


def _sanitize(value: Any) -> str:
    """A filesystem-safe token for a matrix value ('power(0.2)' -> 'power-0.2')."""
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value)).strip("-")


@dataclass
class StudyJob:
    """One point of the study matrix: a fully resolved project configuration.

    Attributes
    ----------
    id
        The stable job identifier: the sanitized matrix values joined with
        ``__``, in dimension order (e.g. ``appenzell__socont2__kge_2012__none``).
    values
        The raw matrix values, keyed by dimension.
    config
        The resolved project configuration (base + patches + study overrides).
    """

    id: str
    values: dict[str, Any]
    config: dict = field(repr=False)


class Study:
    """A comparison study: a list of jobs plus their result store.

    Build it with :func:`load_study`. Run jobs with :meth:`run` (one) or
    :meth:`run_all` (sequential loop); both are idempotent through the JSON
    records in ``results_dir``. Aggregate with :meth:`assess` and compare with
    :meth:`pivot`.
    """

    def __init__(
        self,
        jobs: list[StudyJob],
        dimensions: list[str],
        output_dir: Path,
        base_dir: Path,
        evaluation: dict | None = None,
        name: str | None = None,
        source: str | Path | dict | None = None,
    ) -> None:
        self.jobs = jobs
        self.dimensions = dimensions
        self.output_dir = Path(output_dir)
        self.base_dir = Path(base_dir)
        self.evaluation = evaluation or {}
        self.name = name
        # What load_study was given, so that a worker process can rebuild the
        # study instead of receiving it pickled.
        self.source = source

    @property
    def results_dir(self) -> Path:
        """Where the per-job result records and the scores table live."""
        return self.output_dir / "results"

    def job(self, job_id: str) -> StudyJob:
        """The job with the given id (raises with suggestions if unknown)."""
        for job in self.jobs:
            if job.id == job_id:
                return job
        import difflib

        close = difflib.get_close_matches(job_id, [j.id for j in self.jobs], n=3)
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        raise ConfigurationError(
            f"Unknown job '{job_id}'.{hint} Use 'hydrobricks study list' or "
            f"Study.jobs for the {len(self.jobs)} defined jobs.",
            item_name="job_id",
            item_value=job_id,
            reason="Unknown job id",
        )

    def is_done(self, job_id: str) -> bool:
        """Whether the job already has a result record."""
        return (self.results_dir / f"{job_id}.json").is_file()

    def validate(self) -> None:
        """Validate every job's project configuration (files, columns, ...).

        :func:`load_study` only checks the study structure (matrix, variants,
        calibration settings); this checks each resolved job like
        :func:`~hydrobricks.project.load_project` would — reading the declared
        files — and reports every problem at once, prefixed with the job id.
        """
        from hydrobricks.project import _validate_config

        errors: list[str] = []
        for job in self.jobs:
            job_errors: list[str] = []
            _validate_config(copy.deepcopy(job.config), self.base_dir, job_errors)
            errors.extend(f"job '{job.id}': {e}" for e in job_errors)
        _raise_study_errors(errors, None)

    def run(self, job_id: str, force: bool = False) -> dict:
        """Run one job (calibrate, re-run the best set, assess) idempotently.

        A job with an existing result record is loaded from disk instead of
        recomputed, unless ``force`` is given. Returns the result record:
        the matrix ``values``, the ``calibration_score``, the
        ``calibration_seconds`` it took, the ``best_parameters``, and the
        long-format ``scores`` list (period x transform x metric).
        """
        from hydrobricks.project import load_project

        job = self.job(job_id)
        result_file = self.results_dir / f"{job.id}.json"
        if result_file.is_file() and not force:
            return json.loads(result_file.read_text(encoding="utf-8"))

        project = load_project(copy.deepcopy(job.config), base_dir=self.base_dir)
        calibration = project.calibration or {}
        started = time.perf_counter()
        if calibration.get("repetitions") == 0:
            best = None
        else:
            best = project.calibrate()
        calibration_seconds = time.perf_counter() - started
        project.run()
        if best is None:
            best = _uncalibrated_record(project, calibration)

        metrics = self.evaluation.get("metrics") or [
            calibration.get("objective") or "kge_np"
        ]
        transforms = self.evaluation.get("transforms")
        if not transforms:
            transforms = calibration.get("transform")
            if not isinstance(transforms, list):  # one, or several combined
                transforms = [transforms]

        from hydrobricks.periods import evaluate_periods

        table = evaluate_periods(
            project.model,
            project.observations,
            project.periods,
            metrics=metrics,
            transform=list(transforms),
        )
        scores = [
            {
                "period": str(period),
                "transform": str(transform),
                "metric": str(metric),
                "score": float(table.loc[period, (transform, metric)]),
            }
            for period in table.index
            for transform, metric in table.columns
        ]

        ensemble = _run_job_ensemble(project, metrics, list(transforms))

        record = {
            "job_id": job.id,
            "values": dict(job.values),
            "algorithm": best["algorithm"],
            "repetitions": best["repetitions"],
            # Wall-clock time of the calibration only (model build and
            # assessment excluded), to compare the cost of the algorithms.
            "calibration_seconds": round(calibration_seconds, 3),
            # Parameter sets actually simulated: the budget ('repetitions') is
            # counted differently by each algorithm.
            "model_runs": best.get("model_runs"),
            "calibration_score": float(best["score"]),
            "best_parameters": {
                name: float(value) for name, value in best["parameters"].items()
            },
            "scores": scores,
        }
        if ensemble is not None:
            record.update(ensemble)
        result_file.parent.mkdir(parents=True, exist_ok=True)
        result_file.write_text(
            json.dumps(record, indent=2, sort_keys=False), encoding="utf-8"
        )
        return record

    def forcing_signature(self, job: StudyJob) -> str:
        """What the shared forcing cache of a job depends on.

        The regridded forcing is keyed by the hydro units and the forcing
        sources, so every job with the same signature reuses the same cache
        entries — whatever the model or the calibration settings.
        """
        return json.dumps(
            [job.config.get("hydro_units"), job.config.get("forcing")],
            sort_keys=True,
            default=str,
        )

    def warm_up(
        self,
        jobs: list[StudyJob] | None = None,
        workers: int = 1,
        on_done: Callable[[str, str | None], None] | None = None,
    ) -> None:
        """Compute the shared forcing of each distinct setup once, up front.

        Jobs sharing a catchment share the study cache, and the expensive step
        (regridding gridded forcing onto the hydro units) depends only on that
        catchment. Running the jobs cold would have every job of a catchment
        recompute it at the same time, none of them able to reuse the others'
        result; this does it once per distinct :meth:`forcing_signature`.

        Parameters
        ----------
        jobs
            The jobs to cover. Default: every job of the study.
        workers
            How many setups to compute at once, in separate processes.
        on_done
            Called with ``(job id, error message or None)`` as each setup
            finishes, for progress reporting.
        """
        representatives: dict[str, StudyJob] = {}
        for job in self.jobs if jobs is None else jobs:
            representatives.setdefault(self.forcing_signature(job), job)

        job_ids = [job.id for job in representatives.values()]
        for job_id, error in self._map_over_jobs(_warm_up_job, job_ids, workers):
            if on_done is not None:
                on_done(job_id, error)

    def run_all(
        self,
        force: bool = False,
        workers: int = 1,
        warmup: bool = False,
        on_done: Callable[[str, dict | None, str | None], None] | None = None,
    ) -> pd.DataFrame:
        """Run every job (skipping finished ones), then assess.

        Parameters
        ----------
        force
            Recompute the jobs that already have a result.
        workers
            How many jobs to run at once, each in its own process (1, the
            default, runs them sequentially in this process). The jobs are
            independent, so this is the way to use a multi-core machine; the
            model itself is single-threaded.
        warmup
            Compute the shared forcing of each distinct setup before running
            the jobs (see :meth:`warm_up`). Worth it when several jobs share a
            catchment, which is the usual case for a comparison matrix.
        on_done
            Called with ``(job id, result record or None, error message or
            None)`` as each job finishes, for progress reporting.
        """
        pending = [job.id for job in self.jobs if force or not self.is_done(job.id)]

        if warmup and pending:
            by_id = {job.id: job for job in self.jobs}
            self.warm_up([by_id[job_id] for job_id in pending], workers=workers)

        if workers <= 1:
            for job_id in pending:
                record, error = None, None
                try:
                    record = self.run(job_id, force=force)
                except Exception as err:  # noqa: BLE001 - reported per job
                    error = _error_message(err)
                if on_done is not None:
                    on_done(job_id, record, error)
        else:
            for job_id, record, error in self._map_over_jobs(
                _run_job, pending, workers, force=force
            ):
                if on_done is not None:
                    on_done(job_id, record, error)

        return self.assess()

    def _map_over_jobs(
        self, function: Callable, job_ids: list[str], workers: int, **kwargs: Any
    ) -> Iterator[tuple]:
        """Apply a worker function to the jobs, in this process or in a pool.

        The workers rebuild the study from :attr:`source` rather than receiving
        it pickled, and each is pinned to a single BLAS thread: the model is
        single-threaded, so a thread per core in every worker would only thrash.
        """
        if not job_ids:
            return
        if workers <= 1 or len(job_ids) == 1:
            for job_id in job_ids:
                yield function(self.source, self.base_dir, job_id, **kwargs)
            return

        if self.source is None:
            raise ConfigurationError(
                "This study was not built by load_study, so its jobs cannot be "
                "rebuilt in a worker process; run it with workers=1.",
                item_name="workers",
                reason="No study source to rebuild from",
            )

        from concurrent.futures import ProcessPoolExecutor, as_completed

        # One job per worker process, which then exits: a calibration holds the
        # whole forcing of its catchment, and a pool's workers otherwise live as
        # long as the pool — the memory of every finished job would stay resident
        # until the last one ends, which is when the biggest jobs are still
        # running.
        with ProcessPoolExecutor(
            max_workers=min(workers, len(job_ids)),
            initializer=_init_worker,
            max_tasks_per_child=1,
        ) as pool:
            futures = [
                pool.submit(function, self.source, self.base_dir, job_id, **kwargs)
                for job_id in job_ids
            ]
            for future in as_completed(futures):
                yield future.result()

    def assess(self) -> pd.DataFrame:
        """Aggregate the finished jobs into a tidy scores table.

        Returns a long-format DataFrame with one column per matrix dimension
        plus ``job_id``, ``period``, ``transform``, ``metric``, ``score``,
        ``calibration_score``, ``calibration_seconds`` (the wall-clock time
        of the calibration) and ``model_runs`` (the parameter sets actually
        simulated), and writes it to ``results/scores.csv``.
        """
        records = []
        for file in sorted(self.results_dir.glob("*.json")):
            records.append(json.loads(file.read_text(encoding="utf-8")))
        if not records:
            raise ConfigurationError(
                f"No job results found in '{self.results_dir}'. Run the jobs "
                "first (Study.run_all or 'hydrobricks study run').",
                item_name="results",
                reason="No results to assess",
            )
        rows = []
        for record in records:
            for score in record["scores"]:
                rows.append(
                    {
                        **record["values"],
                        "job_id": record["job_id"],
                        "period": score["period"],
                        # 'eval_' prefixes so a matrix dimension may be named
                        # 'transform'/'metric' (calibration vs evaluation).
                        "eval_transform": score["transform"],
                        "eval_metric": score["metric"],
                        "score": score["score"],
                        "calibration_score": record["calibration_score"],
                        "calibration_seconds": record.get("calibration_seconds"),
                        "model_runs": record.get("model_runs"),
                    }
                )
        table = pd.DataFrame(rows)
        table.to_csv(self.results_dir / "scores.csv", index=False)
        return table

    def assess_ensemble(self) -> pd.DataFrame:
        """Aggregate the parameter ensembles of the finished jobs.

        The counterpart of :meth:`assess` for the jobs that ran an ensemble
        (an ``ensemble`` section in their configuration): one row per job,
        parameter set, period, transform and metric, so the spread of a job's
        scores can be read next to its best set's. Written to
        ``results/ensemble_scores.csv``.

        Returns
        -------
        pandas.DataFrame
            One column per matrix dimension plus ``job_id``, ``set_id``,
            ``period``, ``eval_transform``, ``eval_metric`` and ``score``.

        Raises
        ------
        ConfigurationError
            If no finished job ran an ensemble.
        """
        rows = []
        for file in sorted(self.results_dir.glob("*.json")):
            record = json.loads(file.read_text(encoding="utf-8"))
            for score in record.get("ensemble_scores") or []:
                rows.append(
                    {
                        **record["values"],
                        "job_id": record["job_id"],
                        "set_id": score["set_id"],
                        "period": score["period"],
                        "eval_transform": score["transform"],
                        "eval_metric": score["metric"],
                        "score": score["score"],
                    }
                )
        if not rows:
            raise ConfigurationError(
                f"No job of '{self.results_dir}' ran a parameter ensemble. Add "
                "an 'ensemble' section to the study's base configuration and "
                "run the jobs again (--force).",
                item_name="ensemble",
                reason="No ensemble results",
            )
        table = pd.DataFrame(rows)
        table.to_csv(self.results_dir / "ensemble_scores.csv", index=False)
        return table

    def assess_coverage(self) -> pd.DataFrame:
        """Aggregate how well the ensemble bands hold the observations.

        One row per job and period, from the finished jobs that ran an
        ensemble: the share of the observations inside the band
        (``coverage``, against a nominal ``upper - lower``), on which side the
        band misses (``below``, ``above``), its width (``band_width``,
        ``relative_width``), the coverage of the high and low flows and the
        number of observations (see :meth:`EnsembleRun.coverage
        <hydrobricks.EnsembleRun.coverage>`). Written to
        ``results/ensemble_coverage.csv``.

        Returns
        -------
        pandas.DataFrame
            One column per matrix dimension plus ``job_id``, ``period``,
            ``lower``, ``upper`` and the coverage figures.

        Raises
        ------
        ConfigurationError
            If no finished job recorded the coverage of an ensemble (none ran
            one, or they ran without observations or without the series).
        """
        rows = []
        for file in sorted(self.results_dir.glob("*.json")):
            record = json.loads(file.read_text(encoding="utf-8"))
            for row in record.get("ensemble_coverage") or []:
                rows.append({**record["values"], "job_id": record["job_id"], **row})
        if not rows:
            raise ConfigurationError(
                f"No job of '{self.results_dir}' recorded the coverage of a "
                "parameter ensemble. It needs an 'ensemble' section, "
                "observations and the series (keep_discharge: true); jobs run "
                "before the coverage was recorded need --force.",
                item_name="ensemble",
                reason="No ensemble coverage",
            )
        table = pd.DataFrame(rows)
        table.to_csv(self.results_dir / "ensemble_coverage.csv", index=False)
        return table

    def combine_ensembles(
        self,
        across: str | None,
        how: str = "best",
        keep: int | None = None,
        dedup_tol: float = 0.0,
        name: str | None = None,
        workers: int = 1,
    ) -> pd.DataFrame:
        """Run one ensemble per matrix cell, out of the jobs of a dimension.

        The jobs that differ only by ``across`` (typically the calibration
        seed) are calibrations of the same setup; their parameter sets are
        gathered into one ensemble per remaining cell, which is run over the
        full span and scored like a job's own ensemble:

        - ``how='best'``: the best set of each job - one optimum per
          calibration (e.g. 10 DDS seeds give 10 sets);
        - ``how='pooled'``: the sets each job retained (its ``ensemble``
          section), selected again together - the best ``keep`` of all the
          calibrations. A job's retained sets are its best ones, so this is the
          best ``keep`` of the pooled samples without any calibration database.

        With ``across=None`` every job is its own cell: ``how='pooled'`` then
        selects again among the sets the job retained, e.g. the best 10 of its
        best 100 as they come, or the best 10 that differ from one another
        (``dedup_tol``) - two ensembles out of one calibration.

        Parameters
        ----------
        across
            The matrix dimension the jobs are combined over, or ``None`` to
            select again within each job.
        how
            ``'best'`` or ``'pooled'``.
        keep
            The sets kept per cell. Default: all for ``'best'``, the number of
            combined jobs for ``'pooled'``.
        dedup_tol
            Drop the sets repeating another within this fraction of the
            parameter ranges (see :meth:`ParameterEnsemble.select
            <hydrobricks.ParameterEnsemble.select>`); two seeds may reach the
            same optimum.
        name
            The name of the combination, in the output paths. Default:
            ``'<how>_<across>'`` (``'<how>_job'`` without ``across``).
        workers
            Sets run at the same time per cell (see :meth:`Project.run_ensemble
            <hydrobricks.Project.run_ensemble>`).

        Returns
        -------
        pandas.DataFrame
            The coverage of every cell's band, one row per cell and period
            (the matrix dimensions but ``across``, ``combination``, ``cell``,
            ``sets``, ``period`` and the coverage figures). Each cell's ensemble
            is written to ``<output>/combined/<name>/<cell>/ensemble/``; the
            coverage and the per-set scores of all the cells to
            ``results/combined_<name>_coverage.csv`` and ``..._scores.csv``.
        """
        from hydrobricks.ensemble import (
            SET_ID,
            ParameterEnsemble,
            parameter_ranges,
            parameter_transforms,
        )
        from hydrobricks.project import load_project

        if across is not None and across not in self.dimensions:
            raise ConfigurationError(
                f"'{across}' is not a dimension of the study "
                f"({', '.join(self.dimensions)}).",
                item_name="across",
                item_value=across,
                reason="Unknown dimension",
            )
        if how not in ("best", "pooled"):
            raise ConfigurationError(
                f"how must be 'best' or 'pooled', got {how!r}.",
                item_name="how",
                item_value=how,
                reason="Unknown combination",
            )
        name = _sanitize(name or f"{how}_{across or 'job'}")
        others = [d for d in self.dimensions if d != across]

        groups: dict[str, list[tuple[StudyJob, dict]]] = {}
        for job in self.jobs:
            record_file = self.results_dir / f"{job.id}.json"
            if not record_file.is_file():
                continue
            record = json.loads(record_file.read_text(encoding="utf-8"))
            cell = "__".join(_sanitize(job.values[d]) for d in others) or "all"
            groups.setdefault(cell, []).append((job, record))
        if not groups:
            raise ConfigurationError(
                f"No finished job in '{self.results_dir}' to combine.",
                item_name="across",
                reason="No finished job",
            )

        metrics = self.evaluation.get("metrics") or None
        transforms = self.evaluation.get("transforms") or None
        coverage_rows: list[dict] = []
        score_rows: list[dict] = []
        # The cells often differ only by how they were calibrated (seed,
        # algorithm): one built project serves all those, as building one
        # (the forcing above all) costs far more than running a few sets.
        projects: dict[str, Any] = {}
        for cell, members in groups.items():
            job = members[0][0]
            signature = _run_signature(job.config)
            if signature not in projects:
                config = copy.deepcopy(job.config)
                config["output"] = str(self.output_dir / "combined" / name / cell)
                projects[signature] = load_project(config, base_dir=self.base_dir)
            project = projects[signature]
            project.output_dir = self.output_dir / "combined" / name / cell

            pooled = _combined_sets(members, how, self.base_dir)
            names = pooled.parameter_names
            ranges = parameter_ranges(project.parameters, names)
            scales = parameter_transforms(project.parameters, names)
            pooled = ParameterEnsemble(pooled.table, ranges=ranges, transforms=scales)
            limit = keep
            if limit is None and how == "pooled":
                limit = len(members)
            if limit is not None or dedup_tol > 0:
                pooled = pooled.select(keep=limit, dedup_tol=dedup_tol)
            table = pooled.table.copy()
            table[SET_ID] = range(len(table))
            ensemble = ParameterEnsemble(
                table, ranges=ranges, name=f"{name}/{cell}", transforms=scales
            )

            run = project.run_ensemble(
                sets=ensemble,
                metrics=metrics,
                transforms=transforms,
                workers=workers,
            )
            labels = {
                **{d: job.values[d] for d in others},
                "combination": name,
                "cell": cell,
                "sets": len(run),
            }
            coverage = project.ensemble_coverage(run)
            if coverage is not None:
                for period, row in coverage.to_dict(orient="index").items():
                    coverage_rows.append(
                        {**labels, "period": str(period), **_plain(row)}
                    )
            if run.scores is not None:
                for row in run.scores_long().to_dict(orient="records"):
                    score_rows.append({**labels, **row})

        prefix = self.results_dir / f"combined_{name}"
        self.results_dir.mkdir(parents=True, exist_ok=True)
        if score_rows:
            pd.DataFrame(score_rows).to_csv(f"{prefix}_scores.csv", index=False)
        table = pd.DataFrame(coverage_rows)
        if not table.empty:
            table.to_csv(f"{prefix}_coverage.csv", index=False)
        return table

    def band(
        self,
        period: str = "validation",
        metric: str | None = None,
        quantiles: Sequence[float] = (0.05, 0.5, 0.95),
    ) -> pd.DataFrame:
        """The score band of every matrix cell, over its parameter ensemble.

        What :meth:`pivot` is for the best parameter set, for the whole
        ensemble: the quantiles of the score over the retained sets, which is
        the comparison to make when the point scores are close.

        Parameters
        ----------
        period
            The period to compare on. Default: ``'validation'``.
        metric
            Restrict to one evaluation metric. Default: all.
        quantiles
            The quantiles of the score to report.

        Returns
        -------
        pandas.DataFrame
            Dimensions as rows, ``(eval_transform, eval_metric, quantile)`` as
            columns.
        """
        table = self.assess_ensemble()
        table = table[table["period"] == period]
        if metric is not None:
            table = table[table["eval_metric"] == metric]
        if table.empty:
            raise ConfigurationError(
                f"No ensemble score for the '{period}' period"
                + (f" and the '{metric}' metric" if metric else "")
                + ".",
                item_name="period",
                item_value=period,
                reason="No ensemble score to compare",
            )
        index = [d for d in self.dimensions if d in table.columns]
        pivot = table.pivot_table(
            index=index,
            columns=["eval_transform", "eval_metric"],
            values="score",
            aggfunc=[
                *(_quantile_aggregator(q) for q in quantiles),
            ],
        )
        # The aggregation level is named after the quantile, and moved last so
        # the table reads 'transform, metric, quantile'.
        pivot.columns = pivot.columns.set_names("quantile", level=0)
        return pivot.reorder_levels([1, 2, 0], axis=1).sort_index(axis=1)

    def pivot(
        self,
        period: str = "validation",
        metric: str | None = None,
    ) -> pd.DataFrame:
        """A comparison pivot: dimensions as rows, evaluation columns.

        Parameters
        ----------
        period
            The period to compare on. Default: ``'validation'``.
        metric
            Restrict to one evaluation metric. Default: all.
        """
        table = self.assess()
        table = table[table["period"] == period]
        if metric is not None:
            table = table[table["eval_metric"] == metric]
        index = [d for d in self.dimensions if d in table.columns]
        return table.pivot_table(
            index=index, columns=["eval_transform", "eval_metric"], values="score"
        )


# --- Worker processes ----------------------------------------------------------
# The functions a parallel run dispatches. They live at module level so they can
# be pickled to a worker, and rebuild the study from its source rather than
# receiving it: a Study holds resolved configurations, not a picklable handle to
# its files.

# Every library that would otherwise spawn a thread per core in each worker.
_SINGLE_THREADED_ENV = (
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
)


def _uncalibrated_record(project: Any, calibration: dict) -> dict:
    """The record of a job run without calibration, as for a calibrated one: its
    objective on the calibration period and the values of the parameters it would
    have calibrated."""
    from hydrobricks.periods import evaluate_periods

    objective = calibration.get("objective") or "kge_np"
    table = evaluate_periods(
        project.model,
        project.observations,
        project.periods,
        metrics=[objective],
        transform=calibration.get("transform"),
    )
    names = calibration.get("parameters") or []
    return {
        "algorithm": None,
        "repetitions": 0,
        "model_runs": 1,
        # The mean over the transforms when several are combined.
        "score": float(table.loc["calibration"].mean()),
        "parameters": {name: project.parameters.get(name) for name in names},
    }


def _run_job_ensemble(
    project: Any, metrics: list[str], transforms: list
) -> dict | None:
    """Run the job's parameter ensemble, as the record carries it.

    ``None`` when the job declares no ``ensemble`` section, or when it declares
    one that selects out of a calibration but was not calibrated (a
    ``repetitions: 0`` job): there is then nothing to select from, and the job
    is still assessed on its single parameter set.
    """
    if project.ensemble is None:
        return None
    if project.parameter_sets is None and not project.parameter_sets_file.is_file():
        logger.warning(
            "No parameter sets to run: the job declares an 'ensemble' section "
            "but was not calibrated and no '%s' holds sets.",
            project.parameter_sets_file.name,
        )
        return None

    run = project.run_ensemble(metrics=metrics, transforms=transforms)
    long = run.scores_long() if run.scores is not None else None
    coverage = project.ensemble_coverage(run)
    return {
        "ensemble": {
            "size": len(run),
            "skipped": len(run.skipped),
            "file": str(project.parameter_sets_file),
        },
        "ensemble_scores": ([] if long is None else long.to_dict(orient="records")),
        "ensemble_coverage": (
            []
            if coverage is None
            else [
                {"period": str(period), **_plain(row)}
                for period, row in coverage.to_dict(orient="index").items()
            ]
        ),
    }


def _run_signature(config: dict) -> str:
    """What a run of given parameter sets depends on in a job configuration.

    Everything but how the job was calibrated and where it writes.
    """
    relevant = {
        key: value
        for key, value in config.items()
        if key not in ("calibration", "output")
    }
    return json.dumps(relevant, sort_keys=True, default=str)


def _combined_sets(members: list, how: str, base_dir: Path) -> Any:
    """The parameter sets of the jobs of one cell, with their scores.

    ``source`` records the job each set comes from. A relative path in a record
    is relative to the study folder (``base_dir``).
    """
    from hydrobricks.ensemble import ParameterEnsemble

    frames = []
    for job, record in members:
        if how == "best":
            frames.append(
                pd.DataFrame(
                    [
                        {
                            "score": record["calibration_score"],
                            **record["best_parameters"],
                            "source": job.id,
                        }
                    ]
                )
            )
            continue
        info = record.get("ensemble")
        file = Path(base_dir) / info["file"] if info else None
        if file is None or not file.is_file():
            raise ConfigurationError(
                f"Job '{job.id}' retained no parameter sets to pool: give the "
                "jobs an 'ensemble' section that selects sets (e.g. keep: 10), "
                "or combine with how='best'.",
                item_name="how",
                item_value=how,
                reason="No retained sets",
            )
        table = ParameterEnsemble.from_csv(file).table.copy()
        table["source"] = job.id
        frames.append(table)
    table = pd.concat(frames, ignore_index=True).drop(
        columns=["set_id"], errors="ignore"
    )
    return ParameterEnsemble(table)


def _plain(row: dict) -> dict:
    """A record's numbers as JSON-ready floats and ints (NaN as None)."""
    out = {}
    for key, value in row.items():
        if isinstance(value, (int, np.integer)) and not isinstance(value, bool):
            out[key] = int(value)
        else:
            value = float(value)
            out[key] = None if np.isnan(value) else value
    return out


def _init_worker() -> None:
    """Pin a worker process to a single thread per numerical library."""
    for name in _SINGLE_THREADED_ENV:
        os.environ.setdefault(name, "1")


def _error_message(err: BaseException) -> str:
    """The message of an exception (args[0] for the hydrobricks ones)."""
    if isinstance(err, OSError):
        # args[0] is the errno; str() carries the message and the file name.
        return f"{type(err).__name__}: {err}"
    message = err.args[0] if getattr(err, "args", None) else str(err)
    return f"{type(err).__name__}: {message}"


def _run_job(
    source: Any, base_dir: Path, job_id: str, force: bool = False
) -> tuple[str, dict | None, str | None]:
    """Run one job, returning its record or the error it failed with."""
    try:
        study = load_study(source, base_dir=base_dir)
        return job_id, study.run(job_id, force=force), None
    except Exception as err:  # noqa: BLE001 - reported per job, never fatal
        return job_id, None, _error_message(err)


def _warm_up_job(source: Any, base_dir: Path, job_id: str) -> tuple[str, str | None]:
    """Compute the forcing of one job, to fill the shared cache."""
    from hydrobricks.project import load_project

    try:
        study = load_study(source, base_dir=base_dir)
        project = load_project(study.job(job_id).config, base_dir=base_dir, setup=False)
        # The parameter set carries the values of the data parameters that the
        # forcing corrections may reference ('param:' options).
        project.forcing.apply_operations(project.parameters)
        return job_id, None
    except Exception as err:  # noqa: BLE001 - reported per setup, never fatal
        return job_id, _error_message(err)


# --- Loading and matrix resolution --------------------------------------------


def load_study(
    source: str | Path | dict,
    base_dir: str | Path | None = None,
) -> Study:
    """Build a :class:`Study` from a YAML study file (or dict).

    The matrix is resolved into jobs and the study structure is validated
    (dimensions, variants, include/exclude, calibration settings), with all
    problems reported together. The per-job project configurations (declared
    files, columns, ...) are checked when a job runs — or all at once with
    :meth:`Study.validate`.

    Parameters
    ----------
    source
        Path to a YAML study file, or an equivalent (already parsed) mapping.
    base_dir
        Directory used to resolve the relative paths in the configurations.
        Defaults to the study file directory (or the current working directory
        when ``source`` is a dict).
    """
    path: Path | None = None
    if isinstance(source, (str, Path)):
        path = Path(source)
        if not path.is_file():
            raise ConfigurationError(
                f"The study file '{path}' does not exist.",
                item_name="source",
                item_value=str(path),
                reason="File not found",
            )
        try:
            with open(path, encoding="utf-8") as f:
                config = yaml.safe_load(f)
        except yaml.YAMLError as err:
            raise ConfigurationError(
                f"The study file '{path}' is not valid YAML: {err}",
                item_name="source",
                reason="Invalid YAML",
            ) from None
        base = Path(base_dir) if base_dir is not None else path.parent
    elif isinstance(source, dict):
        config = source
        base = Path(base_dir) if base_dir is not None else Path.cwd()
    else:
        raise ConfigurationError(
            "The study source must be a path to a YAML file or a dict, "
            f"not {type(source).__name__}.",
            item_name="source",
            reason="Invalid type",
        )

    if not isinstance(config, dict):
        raise ConfigurationError(
            "The study file must contain a mapping of sections "
            "(base, matrix, variants, ...).",
            item_name="source",
            reason="Not a mapping",
        )

    errors: list[str] = []
    _check_study_keys(config, errors)

    base_config = config.get("base")
    if not isinstance(base_config, dict):
        errors.append("base: this section is required (a project config skeleton).")
        base_config = {}
    variants = _validate_variants(config, errors)
    dimensions, combos = _resolve_matrix(config, variants, errors)
    evaluation = _validate_evaluation(config, errors)
    _raise_study_errors(errors, path)

    output = config.get("output")
    if output is not None and not isinstance(output, str):
        errors.append(f"output: expected a directory path, got {output!r}.")
        output = None
    out_dir = Path(output) if output is not None else Path("study")
    if not out_dir.is_absolute():
        out_dir = base / out_dir

    jobs = _build_jobs(base_config, variants, dimensions, combos, out_dir, errors)
    _raise_study_errors(errors, path)

    name = config.get("name")
    return Study(
        jobs=jobs,
        dimensions=dimensions,
        output_dir=out_dir,
        base_dir=base,
        evaluation=evaluation,
        name=str(name) if name is not None else None,
        source=path if path is not None else config,
    )


def _raise_study_errors(errors: list[str], path: Path | None) -> None:
    if not errors:
        return
    where = f" '{path}'" if path is not None else ""
    plural = "s" if len(errors) > 1 else ""
    raise ConfigurationError(
        f"The study file{where} has {len(errors)} problem{plural}:\n- "
        + "\n- ".join(errors),
        item_name="study",
        reason="Invalid study configuration",
    )


def _check_study_keys(config: dict, errors: list[str]) -> None:
    import difflib

    for key in config:
        if key not in _TOP_LEVEL_KEYS:
            close = difflib.get_close_matches(str(key), sorted(_TOP_LEVEL_KEYS), n=1)
            hint = f"; did you mean '{close[0]}'?" if close else ""
            errors.append(f"study: unknown key '{key}'{hint}")


def _validate_variants(config: dict, errors: list[str]) -> dict:
    section = config.get("variants")
    if section is None:
        return {}
    if not isinstance(section, dict):
        errors.append(
            "variants: expected a mapping of dimension to named config patches."
        )
        return {}
    out: dict[str, dict] = {}
    for dim, patches in section.items():
        if not isinstance(patches, dict) or not all(
            isinstance(p, dict) for p in patches.values()
        ):
            errors.append(
                f"variants.{dim}: expected a mapping of variant name to a "
                "config patch (a mapping)."
            )
            continue
        out[str(dim)] = {str(name): patch for name, patch in patches.items()}
    return out


def _validate_evaluation(config: dict, errors: list[str]) -> dict:
    section = config.get("evaluation")
    if section is None:
        return {}
    if not isinstance(section, dict):
        errors.append("evaluation: expected a mapping (metrics, transforms).")
        return {}
    for key in section:
        if key not in ("metrics", "transforms"):
            errors.append(f"evaluation: unknown key '{key}'.")
    out: dict = {}
    metrics = section.get("metrics")
    if metrics is not None:
        if not isinstance(metrics, list) or not all(
            isinstance(m, str) for m in metrics
        ):
            errors.append("evaluation.metrics: expected a list of metric names.")
        else:
            out["metrics"] = list(metrics)
    transforms = section.get("transforms")
    if transforms is not None:
        if not isinstance(transforms, list):
            errors.append(
                "evaluation.transforms: expected a list of transform " "specifications."
            )
        else:
            from hydrobricks.evaluation.transforms import DischargeTransform

            for spec in transforms:
                try:
                    DischargeTransform.from_spec(
                        None if spec in (None, "none") else spec
                    )
                except (HydroBricksError, ValueError, TypeError) as err:
                    message = err.args[0] if getattr(err, "args", None) else str(err)
                    errors.append(f"evaluation.transforms: {message}")
            out["transforms"] = list(transforms)
    return out


def _resolve_matrix(
    config: dict, variants: dict, errors: list[str]
) -> tuple[list[str], list[dict]]:
    """The matrix dimensions (in order) and the resolved combinations."""
    section = config.get("matrix")
    if not isinstance(section, dict) or not (set(section) - _MATRIX_CONTROL_KEYS):
        errors.append(
            "matrix: this section is required (at least one dimension with a "
            "list of values)."
        )
        return [], []

    dimensions: list[str] = []
    axes: dict[str, list] = {}
    for dim, values in section.items():
        if dim in _MATRIX_CONTROL_KEYS:
            continue
        dim = str(dim)
        if dim in _RESERVED_DIMENSIONS:
            errors.append(
                f"matrix.{dim}: '{dim}' is a reserved results column; rename "
                "the dimension."
            )
            continue
        if not isinstance(values, list) or not values:
            errors.append(f"matrix.{dim}: expected a non-empty list of values.")
            continue
        for value in values:
            if isinstance(value, (dict, list)):
                errors.append(
                    f"matrix.{dim}: values must be scalars (a variant name or "
                    f"a literal), got {value!r}. Put mappings under "
                    f"variants.{dim} and reference them by name."
                )
        dimensions.append(dim)
        axes[dim] = list(values)

    # Every dimension must be applicable to the config.
    for dim in dimensions:
        if dim in variants:
            missing = [
                v for v in axes[dim] if not isinstance(v, str) or v not in variants[dim]
            ]
            if missing:
                errors.append(
                    f"matrix.{dim}: no variant patch for "
                    f"{', '.join(repr(v) for v in missing)}; define them under "
                    f"variants.{dim}."
                )
        elif "." not in dim and dim not in _SHORTHANDS:
            errors.append(
                f"matrix.{dim}: unknown dimension; define patches under "
                f"variants.{dim}, use a dotted config path (e.g. "
                f"'calibration.algorithm') or one of the shorthands "
                f"({', '.join(sorted(_SHORTHANDS))})."
            )
    if errors:
        return dimensions, []

    combos = [
        dict(zip(dimensions, values))
        for values in itertools.product(*(axes[d] for d in dimensions))
    ]

    combos = _apply_exclude(section, dimensions, combos, errors)
    combos = _apply_include(section, variants, dimensions, combos, errors)
    return dimensions, combos


def _apply_exclude(
    section: dict, dimensions: list[str], combos: list[dict], errors: list[str]
) -> list[dict]:
    exclude = section.get("exclude")
    if exclude is None:
        return combos
    if not isinstance(exclude, list) or not all(isinstance(e, dict) for e in exclude):
        errors.append("matrix.exclude: expected a list of {dimension: value} maps.")
        return combos
    for entry in exclude:
        unknown = set(entry) - set(dimensions)
        if unknown:
            errors.append(
                f"matrix.exclude: unknown dimension(s) "
                f"{', '.join(sorted(str(u) for u in unknown))}."
            )
            return combos
    return [
        combo
        for combo in combos
        if not any(
            all(combo[dim] == value for dim, value in entry.items())
            for entry in exclude
        )
    ]


def _apply_include(
    section: dict,
    variants: dict,
    dimensions: list[str],
    combos: list[dict],
    errors: list[str],
) -> list[dict]:
    include = section.get("include")
    if include is None:
        return combos
    if not isinstance(include, list) or not all(isinstance(e, dict) for e in include):
        errors.append("matrix.include: expected a list of {dimension: value} maps.")
        return combos
    combos = list(combos)
    for entry in include:
        if set(entry) != set(dimensions):
            errors.append(
                f"matrix.include: each entry must value every dimension "
                f"({', '.join(dimensions)}), got {sorted(str(k) for k in entry)}."
            )
            continue
        missing = [
            f"{dim}: {entry[dim]!r}"
            for dim in dimensions
            if dim in variants
            and (not isinstance(entry[dim], str) or entry[dim] not in variants[dim])
        ]
        if missing:
            errors.append(
                f"matrix.include: no variant patch for {', '.join(missing)}; "
                "define them under variants."
            )
            continue
        combo = {dim: entry[dim] for dim in dimensions}
        if combo not in combos:
            combos.append(combo)
    return combos


def _build_jobs(
    base_config: dict,
    variants: dict,
    dimensions: list[str],
    combos: list[dict],
    out_dir: Path,
    errors: list[str],
) -> list[StudyJob]:
    jobs: list[StudyJob] = []
    seen: dict[str, dict] = {}
    for combo in combos:
        job_id = "__".join(_sanitize(combo[dim]) for dim in dimensions)
        if job_id in seen:
            if seen[job_id] != combo:
                errors.append(
                    f"job '{job_id}': id collision between {seen[job_id]} and "
                    f"{combo} after sanitization; rename the values."
                )
            continue
        seen[job_id] = combo

        config = copy.deepcopy(base_config)
        for dim in dimensions:
            value = combo[dim]
            if dim in variants:
                config = _deep_merge(config, variants[dim][value])
            elif "." in dim:
                _set_dotted(config, dim, value)
            else:
                _set_dotted(config, _SHORTHANDS[dim], value)

        # Study-level overrides: one output dir per job, one shared cache.
        config["output"] = str(out_dir / "jobs" / job_id)
        if "cache" not in config:
            config["cache"] = str(out_dir / "cache")

        calibration = config.get("calibration")
        uncalibrated = isinstance(calibration, dict) and (
            calibration.get("repetitions") == 0
        )
        if not uncalibrated and (
            not isinstance(calibration, dict)
            or not (calibration.get("repetitions") and calibration.get("parameters"))
        ):
            errors.append(
                f"job '{job_id}': a 'calibration' section with 'repetitions' "
                "and 'parameters' is required (in base or via a variant patch; "
                "'repetitions: 0' runs the job uncalibrated)."
            )

        jobs.append(StudyJob(id=job_id, values=combo, config=config))
    return jobs
