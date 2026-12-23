from collections import defaultdict
from collections.abc import Callable
from typing import Literal, TypedDict

from movielog.exports import exporter
from movielog.exports.repository_data import RepositoryData
from movielog.repository import api as repository_api
from movielog.utils.logging import logger

_CreditKind = Literal["director", "writer", "performer"]


class _JsonMoreCollection(TypedDict):
    name: str
    slug: str
    titles: list[str]


class _JsonMoreCastAndCrewMember(TypedDict):
    name: str
    slug: str
    creditKind: _CreditKind
    titles: list[str]


class _JsonReviewedTitle(TypedDict):
    imdbId: str
    title: str
    sortTitle: str
    releaseYear: str
    releaseDate: str
    genres: list[str]
    review: str
    grade: str
    reviewDate: str
    reviewSequence: str
    countries: list[str]
    originalTitle: str | None
    runtimeMinutes: int
    directorNames: list[str]
    principalCastNames: list[str]
    writerNames: list[str]
    moreCastAndCrew: list[_JsonMoreCastAndCrewMember]
    moreReviews: list[str]
    moreCollections: list[_JsonMoreCollection]
    viewings: list[str]


_TitleIdsByNameId = dict[frozenset[str], set[str]]
_CreditIndex = dict[_CreditKind, _TitleIdsByNameId]
_CollectionIndex = dict[str, set[str]]


def _slice_list[ListType](
    source_list: list[ListType],
    matcher: Callable[[ListType], bool],
) -> list[ListType]:
    """Get a 5-item window around the first matching item, with wraparound.

    Returns 2 items before, the matched item, and 2 items after.
    Raises ValueError if no match is found.
    """
    # Find the index of the first matching item
    try:
        midpoint = next(index for index, item in enumerate(source_list) if matcher(item))
    except StopIteration as e:
        # No matching item found - this indicates inconsistent data
        raise ValueError("No matching item found in list") from e

    # If list has 5 or fewer items, return all of them
    if len(source_list) <= 5:
        return source_list

    # Calculate the slice indices
    result = []
    for offset in range(-2, 3):  # -2, -1, 0, 1, 2
        # Use modulo to handle wraparound
        index = (midpoint + offset) % len(source_list)
        result.append(source_list[index])

    return result


def _build_imdb_id_matcher(
    id_to_match: str,
) -> Callable[[repository_api.Title | repository_api.Review], bool]:
    return lambda item_with_imdb_id: item_with_imdb_id.imdb_id == id_to_match


def _build_json_more_reviews(
    review: repository_api.Review, repository_data: RepositoryData, title_slugs_to_exclude: set[str]
) -> list[str]:
    filtered_titles = filter(
        lambda title: title.slug not in title_slugs_to_exclude, repository_data.reviewed_titles
    )

    sliced_titles = _slice_list(
        source_list=sorted(
            filtered_titles,
            key=lambda title: title.sort_title,
        ),
        matcher=_build_imdb_id_matcher(review.imdb_id),
    )

    return [
        sliced_title.slug
        for sliced_title in sliced_titles
        if sliced_title.imdb_id != review.imdb_id
    ]


def _build_json_more_cast_and_crew(
    review: repository_api.Review,
    credit_index: _CreditIndex,
    repository_data: RepositoryData,
) -> list[_JsonMoreCastAndCrewMember]:
    cast_and_crew: dict[frozenset[str], _JsonMoreCastAndCrewMember] = {}

    for credit_kind, indexed_names in credit_index.items():
        for member_id, member_titles in indexed_names.items():
            if review.imdb_id not in member_titles or len(member_titles) < 5:
                continue

            if member_id in cast_and_crew:
                continue

            cast_and_crew_member = repository_data.cast_and_crew[member_id]

            sliced_titles = _slice_list(
                source_list=sorted(
                    [repository_data.titles[title_id] for title_id in member_titles],
                    key=lambda title: (title.release_date, title.imdb_id),
                ),
                matcher=_build_imdb_id_matcher(review.imdb_id),
            )

            cast_and_crew[member_id] = _JsonMoreCastAndCrewMember(
                name=cast_and_crew_member.name,
                slug=cast_and_crew_member.slug,
                creditKind=credit_kind,
                titles=[title.slug for title in sliced_titles if title.imdb_id != review.imdb_id],
            )

    return [cast_and_crew_member for _member_id, cast_and_crew_member in cast_and_crew.items()]


def _build_json_more_collections(
    review: repository_api.Review,
    collection_index: _CollectionIndex,
    repository_data: RepositoryData,
) -> list[_JsonMoreCollection]:
    more_collections = []

    for collection_slug, collection_title_ids in collection_index.items():
        if review.imdb_id not in collection_title_ids or len(collection_title_ids) < 5:
            continue

        sliced_titles = _slice_list(
            source_list=sorted(
                [repository_data.titles[title_id] for title_id in collection_title_ids],
                key=lambda title: (title.release_date, title.imdb_id),
            ),
            matcher=_build_imdb_id_matcher(review.imdb_id),
        )

        collection = next(
            collection
            for collection in repository_data.collections
            if collection.slug == collection_slug
        )

        more_collections.append(
            _JsonMoreCollection(
                name=collection.name,
                slug=collection.slug,
                titles=[title.slug for title in sliced_titles if title.imdb_id != review.imdb_id],
            )
        )

    return more_collections


def _build_title_slugs_to_exclude_from_more_movies(
    more_cast_and_crew: list[_JsonMoreCastAndCrewMember],
    more_collections: list[_JsonMoreCollection],
) -> set[str]:
    title_slugs = set[str]()

    for cast_and_crew_member in more_cast_and_crew:
        for title in cast_and_crew_member["titles"]:
            title_slugs.add(title)

    for collection in more_collections:
        for title in collection["titles"]:
            title_slugs.add(title)

    return title_slugs


def _build_json_reviewed_title(
    review: repository_api.Review,
    repository_data: RepositoryData,
    credit_index: _CreditIndex,
    collection_index: _CollectionIndex,
) -> _JsonReviewedTitle:
    title = repository_data.titles[review.imdb_id]

    original_title = None if title.original_title == title.title else title.original_title

    viewings = [
        viewing for viewing in repository_data.viewings if viewing.imdb_id == review.imdb_id
    ]

    most_recent_viewing = max(
        [viewing for viewing in viewings if viewing.date == review.date],
        key=lambda viewing: viewing.sequence,
    )

    more_cast_and_crew = _build_json_more_cast_and_crew(
        review=review, credit_index=credit_index, repository_data=repository_data
    )

    more_collections = _build_json_more_collections(
        review=review,
        collection_index=collection_index,
        repository_data=repository_data,
    )

    return _JsonReviewedTitle(
        imdbId=title.imdb_id,
        title=title.title,
        sortTitle=title.sort_title,
        releaseYear=title.release_year,
        review=review.slug,
        grade=review.grade,
        reviewDate=review.date.isoformat(),
        releaseDate=title.release_date,
        genres=title.genres,
        countries=title.countries,
        originalTitle=original_title,
        runtimeMinutes=title.runtime_minutes,
        reviewSequence=most_recent_viewing.sequence,
        directorNames=[director.name for director in title.directors],
        writerNames=list(dict.fromkeys(writer.name for writer in title.writers)),
        principalCastNames=[
            performer.name for index, performer in enumerate(title.performers) if index < 4
        ],
        moreCastAndCrew=more_cast_and_crew,
        moreCollections=more_collections,
        moreReviews=_build_json_more_reviews(
            review=review,
            repository_data=repository_data,
            title_slugs_to_exclude=_build_title_slugs_to_exclude_from_more_movies(
                more_cast_and_crew, more_collections
            ),
        ),
        viewings=[viewing.sequence for viewing in viewings],
    )


def _check_title_for_names(
    title: repository_api.Title,
    credit_index: _CreditIndex,
    repository_data: RepositoryData,
) -> None:
    director_ids = frozenset(director.imdb_id for director in title.directors)

    performer_ids = frozenset(performer.imdb_id for performer in title.performers)

    writer_ids = frozenset(writer.imdb_id for writer in title.writers)

    for name_key in repository_data.cast_and_crew:
        if name_key & writer_ids:
            credit_index["writer"][name_key].add(title.imdb_id)
        if name_key & director_ids:
            credit_index["director"][name_key].add(title.imdb_id)
        if name_key & performer_ids:
            credit_index["performer"][name_key].add(title.imdb_id)


def _add_review_credits(credit_index: _CreditIndex, repository_data: RepositoryData) -> None:
    for reviewed_title in repository_data.reviewed_titles:
        _check_title_for_names(reviewed_title, credit_index, repository_data)


def _build_collection_index(repository_data: RepositoryData) -> _CollectionIndex:
    collection_index: _CollectionIndex = defaultdict(set)

    for collection in repository_data.collections:
        reviewed_collection_titles = repository_data.reviews.keys() & collection.title_ids
        collection_index[collection.slug] = reviewed_collection_titles

    return collection_index


def _build_credit_index(
    repository_data: RepositoryData,
) -> _CreditIndex:
    credit_index: _CreditIndex = {
        "director": defaultdict(set),
        "writer": defaultdict(set),
        "performer": defaultdict(set),
    }

    _add_review_credits(credit_index, repository_data)

    return credit_index


def export(repository_data: RepositoryData) -> None:
    logger.log("==== Begin exporting {}...", "reviewed-titles")

    credit_index = _build_credit_index(repository_data=repository_data)
    collection_index = _build_collection_index(repository_data=repository_data)

    json_reviewed_titles = [
        _build_json_reviewed_title(
            review=review,
            repository_data=repository_data,
            credit_index=credit_index,
            collection_index=collection_index,
        )
        for review in repository_data.reviews.values()
    ]

    exporter.serialize_dicts_to_folder(
        json_reviewed_titles,
        "reviewed-titles",
        filename_key=lambda name: name["review"],
    )
