import datetime as dt
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TypedDict

from movielog.exports import exporter
from movielog.exports.repository_data import RepositoryData
from movielog.repository import api as repository_api
from movielog.utils import list_tools
from movielog.utils.logging import logger

_CREDIT_TEAMS = MappingProxyType({
    frozenset(("nm0751577", "nm0751648")): "The Russo Brothers",
    frozenset(("nm0001053", "nm0001054")): "The Coen Brothers",
})

_STAN_LEE_RULE = frozenset((
    "nm0498278",  # Stan Lee
    "nm1349117",  # Duke the horse
))

_NON_SCREENWRITERS = frozenset((
    "nm0498278",  # Stan Lee
    "nm0456158",  # Jack Kirby
    "nm0522454",  # H.P. Lovecraft
    "nm0001220",  # Ian Fleming
    "nm0831290",  # Bram Stoker
    "nm0000590",  # Edgar Allan Poe
    "nm1293367",  # Larry Lieber
    "nm1411347",  # Don Heck
    "nm0923676",  # Dennis Wheatley
    "nm0800209",  # Joe Simon
    "nm1270209",  # Clark Ashton Smith
    "nm0886597",  # S.S. Van Dine
    "nm0241416",  # Alexandre Dumas
))


class _JsonMostWatchedPersonViewing(TypedDict):
    date: dt.date
    medium: str | None
    venue: str | None
    releaseYear: str
    title: str
    reviewSlug: str | None


class _JsonAllTimeMostWatchedPerson(TypedDict):
    name: str
    count: int
    slug: str | None


class _JsonMostWatchedPerson(TypedDict):
    name: str
    count: int
    slug: str | None
    viewings: list[_JsonMostWatchedPersonViewing]


class _JsonMostWatchedTitle(TypedDict):
    imdbId: str
    releaseYear: str
    reviewSlug: str | None
    title: str
    count: int
    lastViewingDate: str


class _JsonDistribution(TypedDict):
    name: str
    count: int


class _JsonGradeDistribution(_JsonDistribution):
    sortValue: int


class _JsonAllTimeStats(TypedDict):
    watchlistTitlesReviewedCount: int
    gradeDistribution: list[_JsonGradeDistribution]
    statsYears: list[str]
    viewingCount: int
    titleCount: int
    decadeDistribution: list[_JsonDistribution]
    mediaDistribution: list[_JsonDistribution]
    mostWatchedTitles: list[_JsonMostWatchedTitle]
    mostWatchedDirectors: list[_JsonAllTimeMostWatchedPerson]
    mostWatchedWriters: list[_JsonAllTimeMostWatchedPerson]
    mostWatchedPerformers: list[_JsonAllTimeMostWatchedPerson]
    venueDistribution: list[_JsonDistribution]
    reviewCount: int


class _JsonYearStats(TypedDict):
    year: str
    newTitleCount: int
    viewingCount: int
    titleCount: int
    decadeDistribution: list[_JsonDistribution]
    mediaDistribution: list[_JsonDistribution]
    mostWatchedTitles: list[_JsonMostWatchedTitle]
    mostWatchedDirectors: list[_JsonMostWatchedPerson]
    mostWatchedWriters: list[_JsonMostWatchedPerson]
    mostWatchedPerformers: list[_JsonMostWatchedPerson]
    venueDistribution: list[_JsonDistribution]
    reviewCount: int


def _build_json_distributions[ListType](
    distribution_items: Iterable[ListType], key: Callable[[ListType], str]
) -> list[_JsonDistribution]:
    distribution = list_tools.group_list_by_key(distribution_items, key)

    return [
        _JsonDistribution(name=key, count=len(distribution_values))
        for key, distribution_values in distribution.items()
    ]


def _build_json_grade_distributions(
    reviews: Iterable[repository_api.Review],
) -> list[_JsonGradeDistribution]:
    distribution = defaultdict(list)

    for review in reviews:
        distribution[(review.grade, review.grade_value or 0)].append(review)

    return sorted(
        [
            _JsonGradeDistribution(name=grade, count=len(reviews), sortValue=grade_value)
            for (grade, grade_value), reviews in distribution.items()
        ],
        key=lambda distribution: distribution["sortValue"],
        reverse=True,
    )


@dataclass
class _MostWatchedPersonGroup:
    name: str = ""
    viewings: list[repository_api.Viewing] = field(default_factory=list)


_NameImdbId = frozenset[str]


def _remove_viewing_for_credit_team_members(
    viewings_by_name: dict[_NameImdbId, _MostWatchedPersonGroup],
    viewing: repository_api.Viewing,
    team_ids: frozenset[str],
) -> None:
    for team_member_id in team_ids:
        key = frozenset((team_member_id,))
        viewings_by_name[key].viewings = [
            existing_viewing
            for existing_viewing in viewings_by_name[key].viewings
            if existing_viewing.sequence != viewing.sequence
        ]


def _apply_credit_teams_for_viewing(
    viewings_by_name: dict[_NameImdbId, _MostWatchedPersonGroup],
    viewing: repository_api.Viewing,
    credit_names: list[repository_api.CreditName],
) -> None:
    for team_ids, team_name in _CREDIT_TEAMS.items():
        credit_name_ids = {name.imdb_id for name in credit_names}

        if team_ids & credit_name_ids:
            viewings_by_name[team_ids].viewings.append(viewing)
            viewings_by_name[team_ids].name = team_name
            _remove_viewing_for_credit_team_members(
                viewings_by_name=viewings_by_name, viewing=viewing, team_ids=team_ids
            )


def _group_viewings_by_performer(
    viewings: list[repository_api.Viewing],
    repository_data: RepositoryData,
) -> dict[_NameImdbId, _MostWatchedPersonGroup]:
    viewings_by_name: dict[_NameImdbId, _MostWatchedPersonGroup] = defaultdict(
        _MostWatchedPersonGroup
    )

    for viewing in viewings:
        performers = repository_data.titles[viewing.imdb_id].performers
        for performer in performers:
            if performer.imdb_id in _STAN_LEE_RULE:
                continue
            key = frozenset((performer.imdb_id,))
            viewings_by_name[key].name = performer.name
            viewings_by_name[key].viewings.append(viewing)

        _apply_credit_teams_for_viewing(
            viewings_by_name=viewings_by_name,
            viewing=viewing,
            credit_names=repository_data.titles[viewing.imdb_id].performers,
        )

    return viewings_by_name


def _build_most_watched_performers(
    viewings: list[repository_api.Viewing],
    repository_data: RepositoryData,
) -> list[_JsonMostWatchedPerson]:
    viewings_by_name = _group_viewings_by_performer(
        viewings=viewings, repository_data=repository_data
    )

    return _build_most_watched_person_list(
        viewings_by_name=viewings_by_name,
        repository_data=repository_data,
    )


def _build_all_time_most_watched_performers(
    viewings: list[repository_api.Viewing],
    repository_data: RepositoryData,
) -> list[_JsonAllTimeMostWatchedPerson]:
    viewings_by_name = _group_viewings_by_performer(
        viewings=viewings, repository_data=repository_data
    )

    return _build_all_time_most_watched_person_list(
        viewings_by_name=viewings_by_name,
        repository_data=repository_data,
    )


def _group_viewings_by_writer(
    viewings: list[repository_api.Viewing], repository_data: RepositoryData
) -> dict[_NameImdbId, _MostWatchedPersonGroup]:
    viewings_by_name: dict[_NameImdbId, _MostWatchedPersonGroup] = defaultdict(
        _MostWatchedPersonGroup
    )

    for viewing in viewings:
        for writer in repository_data.titles[viewing.imdb_id].writers:
            if writer.imdb_id in _NON_SCREENWRITERS:
                continue
            key = frozenset((writer.imdb_id,))
            viewings_by_name[key].name = writer.name
            if viewing not in viewings_by_name[key].viewings:
                viewings_by_name[key].viewings.append(viewing)

        _apply_credit_teams_for_viewing(
            viewings_by_name=viewings_by_name,
            viewing=viewing,
            credit_names=repository_data.titles[viewing.imdb_id].writers,
        )

    return viewings_by_name


def _build_most_watched_writers(
    viewings: list[repository_api.Viewing],
    repository_data: RepositoryData,
) -> list[_JsonMostWatchedPerson]:
    viewings_by_name = _group_viewings_by_writer(viewings=viewings, repository_data=repository_data)

    return _build_most_watched_person_list(
        viewings_by_name=viewings_by_name,
        repository_data=repository_data,
    )


def _build_all_time_most_watched_writers(
    viewings: list[repository_api.Viewing],
    repository_data: RepositoryData,
) -> list[_JsonAllTimeMostWatchedPerson]:
    viewings_by_name = _group_viewings_by_writer(viewings=viewings, repository_data=repository_data)

    return _build_all_time_most_watched_person_list(
        viewings_by_name=viewings_by_name,
        repository_data=repository_data,
    )


def _build_json_most_watched_person_viewing(
    viewing: repository_api.Viewing, repository_data: RepositoryData
) -> _JsonMostWatchedPersonViewing:
    title = repository_data.titles[viewing.imdb_id]
    review = repository_data.reviews.get(title.imdb_id, None)

    return _JsonMostWatchedPersonViewing(
        title=title.title,
        releaseYear=title.release_year,
        reviewSlug=review.slug if review else None,
        date=viewing.date,
        medium=viewing.medium,
        venue=viewing.venue,
    )


def _group_viewings_by_director(
    viewings: list[repository_api.Viewing],
    repository_data: RepositoryData,
) -> dict[_NameImdbId, _MostWatchedPersonGroup]:
    viewings_by_name: dict[_NameImdbId, _MostWatchedPersonGroup] = defaultdict(
        _MostWatchedPersonGroup
    )

    for viewing in viewings:
        for director in repository_data.titles[viewing.imdb_id].directors:
            key = frozenset((director.imdb_id,))
            viewings_by_name[key].name = director.name
            viewings_by_name[key].viewings.append(viewing)

        _apply_credit_teams_for_viewing(
            viewings_by_name=viewings_by_name,
            viewing=viewing,
            credit_names=repository_data.titles[viewing.imdb_id].directors,
        )

    return viewings_by_name


def _build_most_watched_directors(
    viewings: list[repository_api.Viewing],
    repository_data: RepositoryData,
) -> list[_JsonMostWatchedPerson]:
    viewings_by_name = _group_viewings_by_director(
        viewings=viewings, repository_data=repository_data
    )

    return _build_most_watched_person_list(
        viewings_by_name=viewings_by_name,
        repository_data=repository_data,
    )


def _build_all_time_most_watched_directors(
    viewings: list[repository_api.Viewing],
    repository_data: RepositoryData,
) -> list[_JsonAllTimeMostWatchedPerson]:
    viewings_by_name = _group_viewings_by_director(
        viewings=viewings, repository_data=repository_data
    )

    return _build_all_time_most_watched_person_list(
        viewings_by_name=viewings_by_name,
        repository_data=repository_data,
    )


def _build_most_watched_person_list(
    viewings_by_name: dict[_NameImdbId, _MostWatchedPersonGroup],
    repository_data: RepositoryData,
) -> list[_JsonMostWatchedPerson]:
    most_watched_person_list = []

    for indexed_imdb_id, most_watched_person_group in viewings_by_name.items():
        if len(most_watched_person_group.viewings) < 2:
            continue

        cast_and_crew_member = repository_data.cast_and_crew.get(indexed_imdb_id)

        most_watched_person_list.append(
            _JsonMostWatchedPerson(
                name=most_watched_person_group.name,
                count=len(most_watched_person_group.viewings),
                slug=cast_and_crew_member.slug if cast_and_crew_member else None,
                viewings=[
                    _build_json_most_watched_person_viewing(
                        viewing=viewing,
                        repository_data=repository_data,
                    )
                    for viewing in most_watched_person_group.viewings
                ],
            )
        )

    return sorted(
        most_watched_person_list,
        key=lambda most_watched_person: most_watched_person["count"],
        reverse=True,
    )[:12]


def _build_all_time_most_watched_person_list(
    viewings_by_name: dict[_NameImdbId, _MostWatchedPersonGroup],
    repository_data: RepositoryData,
) -> list[_JsonAllTimeMostWatchedPerson]:
    most_watched_person_list = []

    for indexed_imdb_id, most_watched_person_group in viewings_by_name.items():
        if len(most_watched_person_group.viewings) < 2:
            continue

        cast_and_crew_member = repository_data.cast_and_crew.get(indexed_imdb_id)

        most_watched_person_list.append(
            _JsonAllTimeMostWatchedPerson(
                name=most_watched_person_group.name,
                count=len(most_watched_person_group.viewings),
                slug=cast_and_crew_member.slug if cast_and_crew_member else None,
            )
        )

    return sorted(
        most_watched_person_list,
        key=lambda most_watched_person: most_watched_person["count"],
        reverse=True,
    )[:12]


def _build_most_watched_title(
    imdb_id: str,
    count: int,
    viewings: list[repository_api.Viewing],
    repository_data: RepositoryData,
) -> _JsonMostWatchedTitle:
    title = repository_data.titles[imdb_id]

    review = repository_data.reviews.get(imdb_id, None)

    return _JsonMostWatchedTitle(
        imdbId=title.imdb_id,
        title=title.title,
        releaseYear=title.release_year,
        reviewSlug=review.slug if review else None,
        count=count,
        lastViewingDate=max(
            viewings,
            key=lambda viewing: viewing.date,
        ).date.isoformat(),
    )


def _build_most_watched_titles(
    viewings: list[repository_api.Viewing], repository_data: RepositoryData
) -> list[_JsonMostWatchedTitle]:
    viewings_by_title = list_tools.group_list_by_key(viewings, key=lambda viewing: viewing.imdb_id)

    most_watched_titles = []

    for imdb_id, viewings_for_title in viewings_by_title.items():
        if len(viewings_for_title) < 2:
            continue

        most_watched_titles.append(
            _build_most_watched_title(
                imdb_id=imdb_id,
                count=len(viewings_for_title),
                repository_data=repository_data,
                viewings=viewings_for_title,
            )
        )

    return sorted(
        most_watched_titles,
        key=lambda most_watched_title: (
            f"{most_watched_title['count']:02d}-{most_watched_title['lastViewingDate']}"
        ),
        reverse=True,
    )[:12]


def _build_venue_distribution(
    viewings: list[repository_api.Viewing],
) -> list[_JsonDistribution]:
    return _build_json_distributions(
        [viewing for viewing in viewings if viewing.venue],
        lambda viewing: str(viewing.venue),
    )


def _build_media_distribution(
    viewings: list[repository_api.Viewing],
) -> list[_JsonDistribution]:
    return _build_json_distributions(
        [viewing for viewing in viewings if viewing.medium],
        lambda viewing: str(viewing.medium),
    )


def _build_decade_distribution(
    titles: list[repository_api.Title],
) -> list[_JsonDistribution]:
    return sorted(
        _build_json_distributions(titles, lambda title: f"{title.release_year[:3]}0s"),
        key=lambda distribution: distribution["name"],
    )


def _build_json_year_stats(
    year: str,
    viewings: list[repository_api.Viewing],
    repository_data: RepositoryData,
) -> _JsonYearStats:
    titles = [repository_data.titles[viewing.imdb_id] for viewing in viewings]

    unique_title_ids = {title.imdb_id for title in titles}
    reviews_for_year = {
        title.imdb_id for title in repository_data.reviews.values() if str(title.date.year) == year
    }

    return _JsonYearStats(
        year=year,
        newTitleCount=_new_title_count(
            year=year,
            unique_title_ids_for_year=unique_title_ids,
            repository_data=repository_data,
        ),
        viewingCount=len(viewings),
        titleCount=len(unique_title_ids),
        mediaDistribution=sorted(
            _build_media_distribution(viewings),
            key=lambda distribution: distribution["count"],
            reverse=True,
        )[:10],
        venueDistribution=sorted(
            _build_venue_distribution(viewings),
            key=lambda distribution: distribution["count"],
            reverse=True,
        )[:10],
        decadeDistribution=_build_decade_distribution(titles),
        mostWatchedTitles=_build_most_watched_titles(
            viewings=viewings, repository_data=repository_data
        ),
        mostWatchedDirectors=_build_most_watched_directors(
            viewings=viewings,
            repository_data=repository_data,
        ),
        mostWatchedPerformers=_build_most_watched_performers(
            viewings=viewings,
            repository_data=repository_data,
        ),
        mostWatchedWriters=_build_most_watched_writers(
            viewings=viewings,
            repository_data=repository_data,
        ),
        reviewCount=len(reviews_for_year),
    )


def _build_all_time_json_stats(
    all_stats_years: list[str], repository_data: RepositoryData
) -> _JsonAllTimeStats:
    watchlist_title_ids = _extract_watchlist_title_ids(repository_data=repository_data)

    titles = [repository_data.titles[viewing.imdb_id] for viewing in repository_data.viewings]

    unique_title_ids = {title.imdb_id for title in titles}

    review_ids_from_watchlist = repository_data.reviews.keys() & watchlist_title_ids

    return _JsonAllTimeStats(
        viewingCount=len(repository_data.viewings),
        statsYears=all_stats_years,
        titleCount=len(unique_title_ids),
        reviewCount=len(repository_data.reviews),
        watchlistTitlesReviewedCount=len(review_ids_from_watchlist),
        gradeDistribution=_build_json_grade_distributions(repository_data.reviews.values()),
        mediaDistribution=sorted(
            _build_media_distribution(repository_data.viewings),
            key=lambda distribution: distribution["count"],
            reverse=True,
        )[:10],
        venueDistribution=sorted(
            _build_venue_distribution(repository_data.viewings),
            key=lambda distribution: distribution["count"],
            reverse=True,
        )[:10],
        decadeDistribution=_build_decade_distribution(titles),
        mostWatchedTitles=_build_most_watched_titles(
            viewings=repository_data.viewings, repository_data=repository_data
        ),
        mostWatchedDirectors=_build_all_time_most_watched_directors(
            viewings=repository_data.viewings,
            repository_data=repository_data,
        ),
        mostWatchedPerformers=_build_all_time_most_watched_performers(
            viewings=repository_data.viewings,
            repository_data=repository_data,
        ),
        mostWatchedWriters=_build_all_time_most_watched_writers(
            viewings=repository_data.viewings,
            repository_data=repository_data,
        ),
    )


def _extract_watchlist_title_ids(repository_data: RepositoryData) -> set[str]:
    watchlist_title_ids = {
        title_id for collection in repository_data.collections for title_id in collection.title_ids
    }

    for person_kind in repository_api.WATCHLIST_PERSON_KINDS:
        for watchlist_person in repository_data.watchlist_people[person_kind]:
            for title_id in watchlist_person.title_ids:
                watchlist_title_ids.add(title_id)

    return watchlist_title_ids


def _new_title_count(
    year: str, unique_title_ids_for_year: set[str], repository_data: RepositoryData
) -> int:
    older_title_ids = {
        viewing.imdb_id for viewing in repository_data.viewings if str(viewing.date.year) < year
    }

    return len(unique_title_ids_for_year.difference(older_title_ids))


def export(repository_data: RepositoryData) -> None:
    logger.log("==== Begin exporting {}...", "stats")

    viewings_by_year = list_tools.group_list_by_key(
        repository_data.viewings,
        lambda viewing: str(viewing.date.year),
    )

    all_stats_years = [year for year in viewings_by_year if year > "2011"]

    all_time_stats = _build_all_time_json_stats(
        all_stats_years=all_stats_years, repository_data=repository_data
    )

    exporter.serialize_dict(all_time_stats, "all-time-stats")

    year_stats = []

    for year, viewings_for_year in viewings_by_year.items():
        if year > "2011":
            year_stats.append(
                _build_json_year_stats(
                    year=year,
                    viewings=viewings_for_year,
                    repository_data=repository_data,
                )
            )

    exporter.serialize_dicts_to_folder(
        year_stats,
        "year-stats",
        filename_key=lambda stats: stats["year"],
    )
