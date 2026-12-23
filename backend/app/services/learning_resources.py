"""Small, offline index of learning resources checked on official sources.

This is a curated starter catalogue, not a crawler. Requests never contact a
third party; `verified_free_on` records when the public free-access claim was
checked and should be refreshed when the catalogue is maintained.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass


@dataclass(frozen=True, slots=True)
class LearningResource:
    id: str
    title: str
    provider: str
    url: str
    summary: str
    topics: tuple[str, ...]
    level: str
    format: str
    free_access: str
    verified_free_on: str

    def as_dict(self) -> dict[str, object]:
        value = asdict(self)
        value["topics"] = list(self.topics)
        return value


CURATED_RESOURCES: tuple[LearningResource, ...] = (
    LearningResource(
        id="python-official-tutorial",
        title="The Python Tutorial",
        provider="Python Software Foundation",
        url="https://docs.python.org/3/tutorial/",
        summary="Official tutorial for programmers learning Python, with language and standard-library fundamentals.",
        topics=("python", "programming", "language", "standard library"),
        level="beginner",
        format="documentation",
        free_access="Official documentation; the Python interpreter is freely available.",
        verified_free_on="2026-12-16",
    ),
    LearningResource(
        id="freecodecamp-catalog",
        title="freeCodeCamp Learning Catalog",
        provider="freeCodeCamp",
        url="https://www.freecodecamp.org/catalog",
        summary="Interactive lessons and projects across web development, JavaScript, Python, databases, and APIs.",
        topics=("html", "css", "javascript", "python", "databases", "apis", "web development"),
        level="beginner-intermediate",
        format="interactive courses and projects",
        free_access="The provider advertises its learning curriculum as free.",
        verified_free_on="2026-12-16",
    ),
    LearningResource(
        id="odin-full-stack-javascript",
        title="Full Stack JavaScript Path",
        provider="The Odin Project",
        url="https://www.theodinproject.com/paths/full-stack-javascript",
        summary="Ordered, project-based curriculum covering responsive web development, JavaScript, React, databases, and Node.js.",
        topics=("html", "css", "javascript", "react", "databases", "node.js", "web development"),
        level="beginner-intermediate",
        format="curriculum and projects",
        free_access="The provider states that its full-stack curriculum is free.",
        verified_free_on="2026-12-16",
    ),
)


def search_learning_resources(
    *, query: str | None = None, skill: str | None = None
) -> list[dict[str, object]]:
    """Filter the immutable local catalogue by words or a topic tag."""
    query_text = (query or "").strip().casefold()
    skill_text = (skill or "").strip().casefold()
    results: list[dict[str, object]] = []
    for resource in CURATED_RESOURCES:
        searchable = " ".join(
            (resource.title, resource.provider, resource.summary, *resource.topics)
        ).casefold()
        if query_text and query_text not in searchable:
            continue
        if skill_text and not any(
            skill_text in topic.casefold() for topic in resource.topics
        ):
            continue
        results.append(resource.as_dict())
    return results


def recommend_learning_resources(
    skills: list[dict[str, object]],
) -> list[dict[str, object]]:
    """Rank checked-in resources using only saved skill and assessment data.

    A resource is returned only when one or more of its checked-in topic tags
    match a tracked skill name. Lower saved assessment scores raise its priority;
    when no score exists, the user's selected skill level provides a modest
    tie-break. No missing evidence is inferred.
    """
    tracked = [
        skill
        for skill in skills
        if isinstance(skill.get("name"), str) and str(skill["name"]).strip()
    ]
    if not tracked:
        return []

    def normalise(value: str) -> tuple[str, set[str]]:
        text = re.sub(r"[^a-z0-9+#.]+", " ", value.casefold()).strip()
        return text, set(text.split())

    candidates: list[tuple[int, int, int, dict[str, object]]] = []
    for index, resource in enumerate(CURATED_RESOURCES):
        topic_forms = [normalise(topic) for topic in resource.topics]
        matched: list[dict[str, object]] = []
        priority = 0
        for skill in tracked:
            name = str(skill["name"]).strip()
            skill_form, skill_words = normalise(name)
            if not any(
                skill_form == topic_form
                or bool(skill_words and skill_words <= topic_words)
                for topic_form, topic_words in topic_forms
            ):
                continue
            level = skill.get("level")
            level = level if isinstance(level, int) and not isinstance(level, bool) else 0
            score = skill.get("latest_score")
            score = score if isinstance(score, int) and not isinstance(score, bool) and 0 <= score <= 100 else None
            # Priority is explicitly based on saved fields, not a predicted fit.
            priority += 5 - min(5, max(0, level))
            if score is not None:
                priority += (100 - score) // 20
            matched.append({
                "id": skill.get("id"),
                "name": name,
                "level": level,
                "latest_score": score,
            })
        if not matched:
            continue
        item = resource.as_dict()
        item["matched_skills"] = matched
        item["matched_skill_count"] = len(matched)
        item["priority_score"] = priority
        candidates.append((len(matched), priority, -index, item))

    candidates.sort(key=lambda entry: (-entry[0], -entry[1], -entry[2]))
    return [item for _, _, _, item in candidates]


@dataclass(frozen=True, slots=True)
class LearningExercise:
    id: str
    title: str
    skill_tags: tuple[str, ...]
    level: int
    estimated_minutes: int
    objective: str
    instructions: tuple[str, ...]
    acceptance_criteria: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        value = asdict(self)
        value["skill_tags"] = list(self.skill_tags)
        value["instructions"] = list(self.instructions)
        value["acceptance_criteria"] = list(self.acceptance_criteria)
        return value


# Authored, offline practice material. These prompts describe work for the
# user's own workspace; they do not claim that a task has been attempted.
CURATED_EXERCISES: tuple[LearningExercise, ...] = (
    LearningExercise(
        id="python-dictionary-counts", title="Count words with a dictionary",
        skill_tags=("python",), level=1, estimated_minutes=25,
        objective="Practice dictionaries, normalization, and small testable functions.",
        instructions=("Write a function that counts words in a text string.", "Normalize case and ignore surrounding punctuation.", "Keep the implementation in a small module with a clear signature."),
        acceptance_criteria=("Repeated words are counted case-insensitively.", "Empty input returns an empty result.", "Tests cover punctuation, repeated words, and empty input."),
    ),
    LearningExercise(
        id="javascript-safe-filter", title="Build a safe list filter",
        skill_tags=("javascript", "typescript"), level=2, estimated_minutes=30,
        objective="Practice array transformations, input normalization, and edge cases.",
        instructions=("Create a pure function that filters records by a query.", "Trim the query and compare case-insensitively.", "Preserve the input order and avoid mutating the input array."),
        acceptance_criteria=("Blank queries return all records.", "Missing optional labels do not throw.", "Tests verify order, case handling, blank input, and immutability."),
    ),
    LearningExercise(
        id="react-search-panel", title="Create an accessible search panel",
        skill_tags=("react", "frontend", "accessibility"), level=3, estimated_minutes=45,
        objective="Practice controlled state, derived rendering, and accessible form markup.",
        instructions=("Build a controlled search input and a small result list.", "Show a clear empty state when no items match.", "Keep filtering derived from the original list."),
        acceptance_criteria=("The input has a visible label.", "Typing updates results without mutating source data.", "The no-results state is announced with suitable semantic markup."),
    ),
    LearningExercise(
        id="sql-project-summary", title="Write a grouped project summary query",
        skill_tags=("sql", "sqlite", "database"), level=3, estimated_minutes=35,
        objective="Practice joins, aggregation, and safe null handling.",
        instructions=("Summarize task counts by project and status.", "Include projects with no tasks where the schema allows it.", "Use bound values for any user-provided filter."),
        acceptance_criteria=("Counts are grouped by project and status.", "Projects with no matching tasks are represented consistently.", "A test checks empty and populated project cases."),
    ),
    LearningExercise(
        id="api-validation-contract", title="Add a validated JSON endpoint",
        skill_tags=("api", "rest", "fastapi", "http"), level=3, estimated_minutes=40,
        objective="Practice request validation, explicit response contracts, and error behavior.",
        instructions=("Create a small endpoint accepting a bounded JSON payload.", "Reject unknown fields and invalid values.", "Return a documented response and stable error shape."),
        acceptance_criteria=("Valid input returns the documented status and shape.", "Invalid input is rejected without writes.", "Tests cover valid, missing, extra, and out-of-range fields."),
    ),
    LearningExercise(
        id="regression-test-fix", title="Turn a bug report into a regression test",
        skill_tags=("testing", "pytest", "quality assurance"), level=2, estimated_minutes=30,
        objective="Practice reproducing a defect before changing behavior.",
        instructions=("Choose one small defect from a local project issue or bug report.", "Write a focused test that fails on the current behavior.", "Make the smallest fix and rerun the targeted test."),
        acceptance_criteria=("The test fails before the fix and passes afterward.", "The test describes observable behavior rather than private implementation.", "Unrelated tests remain unchanged."),
    ),
)


def _normalised_skill(value: str) -> tuple[str, set[str]]:
    text = re.sub(r"[^a-z0-9+#.]+", " ", value.casefold()).strip()
    return text, set(text.split())


def learning_exercise_matches_skill(exercise: LearningExercise, name: str) -> bool:
    skill_form, skill_words = _normalised_skill(name)
    return bool(skill_form) and any(
        skill_form == topic_form or bool(skill_words and skill_words <= topic_words)
        for topic_form, topic_words in (_normalised_skill(topic) for topic in exercise.skill_tags)
    )


def get_learning_exercise(exercise_id: str) -> LearningExercise | None:
    return next((item for item in CURATED_EXERCISES if item.id == exercise_id), None)


def search_learning_exercises(
    *, query: str | None = None, skill: str | None = None, level: int | None = None,
) -> list[dict[str, object]]:
    query_text = (query or "").strip().casefold()
    skill_text = (skill or "").strip()
    results: list[dict[str, object]] = []
    for exercise in CURATED_EXERCISES:
        searchable = " ".join((exercise.title, exercise.objective, *exercise.instructions, *exercise.acceptance_criteria, *exercise.skill_tags)).casefold()
        if query_text and query_text not in searchable:
            continue
        if skill_text and not learning_exercise_matches_skill(exercise, skill_text):
            continue
        if level is not None and exercise.level != level:
            continue
        results.append(exercise.as_dict())
    return results


def recommend_learning_exercises(skills: list[dict[str, object]]) -> list[dict[str, object]]:
    candidates: list[tuple[int, int, int, dict[str, object]]] = []
    for index, exercise in enumerate(CURATED_EXERCISES):
        matched: list[dict[str, object]] = []
        priority = 0
        for skill in skills:
            name = skill.get("name")
            if not isinstance(name, str) or not learning_exercise_matches_skill(exercise, name):
                continue
            level = skill.get("level")
            level = level if isinstance(level, int) and not isinstance(level, bool) else 0
            score = skill.get("latest_score")
            score = score if isinstance(score, int) and not isinstance(score, bool) and 0 <= score <= 100 else None
            priority += max(0, 5 - level) + ((100 - score) // 20 if score is not None else 0)
            matched.append({"id": skill.get("id"), "name": name, "level": level, "latest_score": score})
        if not matched:
            continue
        item = exercise.as_dict()
        item["matched_skills"] = matched
        item["matched_skill_count"] = len(matched)
        item["priority_score"] = priority
        candidates.append((len(matched), priority, -index, item))
    candidates.sort(key=lambda entry: (-entry[0], -entry[1], -entry[2]))
    return [item for _, _, _, item in candidates]
