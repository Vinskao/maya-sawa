import pytest
from sqlalchemy import create_engine

from maya_sawa.databases.run_film_db import RunFilmDatabase
from maya_sawa.services import film_wake
from maya_sawa.services.film_wake import AGAIN_SECONDS, FilmWake, missing_films, start_job

RUN = {"id": "a", "day": "2026-12-19"}


def test_only_the_newest_runs_without_a_film_are_missing():
    runs = [{"id": str(i), "day": f"2026-11-{i + 1:02d}"} for i in range(14)]
    missing = missing_films(runs, {("13", "zh")})
    assert ("13", "en") in missing and ("13", "zh") not in missing
    assert {run for run, _ in missing} == {str(i) for i in range(2, 14)}


def test_the_job_is_asked_for_once_then_for_a_new_run_or_after_six_hours():
    now, asked = [0.0], []
    wake = FilmWake(lambda: asked.append(now[0]), lambda: now[0])
    assert not wake.check([RUN], {("a", "zh"), ("a", "en")})
    assert wake.check([RUN], set()) and not wake.check([RUN], set())
    assert not wake.check([RUN], {("a", "zh")})                     # one done, the other still on its way
    assert wake.check([RUN, {"id": "b", "day": "2026-12-23"}], set())
    now[0] = AGAIN_SECONDS + 1
    assert wake.check([RUN], set()) and len(asked) == 3


def test_a_refused_start_is_tried_again_and_never_shows_the_token():
    class Github:
        status_code = 403

        def post(self, url, **options):
            assert url.endswith("/run-films.yml/dispatches") and options["json"] == {"ref": "dev"}
            return self
    wake = FilmWake(lambda: start_job("very-secret", Github()), lambda: 0.0)
    for _ in range(2):
        with pytest.raises(RuntimeError) as error:
            wake.check([RUN], set())
        assert "very-secret" not in str(error.value)


def test_the_store_lists_what_it_has(tmp_path):
    films = RunFilmDatabase(create_engine(f"sqlite:///{tmp_path / 'films.db'}"))
    films.save("a", "zh", "2-1-1", b"x")
    assert films.stored() == {("a", "zh")} and film_wake.FILMED_RUNS == 12
