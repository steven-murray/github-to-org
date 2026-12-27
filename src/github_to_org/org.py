"""Methods for creating an Org structure/file."""

from __future__ import annotations

import datetime as dt
import logging
import re
import warnings
from collections.abc import Collection
from pathlib import Path

from github.Issue import Issue

from .cfg import get_repo_config
from .github import get_requested_reviews
from .priorities import get_priority
from .schedules import get_schedule

logger = logging.getLogger(__name__)


def get_node_level(line) -> int:
    """Get the node level of a line, returning 0 if the line doesn't define a node."""
    if line.strip().startswith("*"):
        return len(line.strip().split(" ")[0])
    else:
        return 0


def get_org_node(
    repo_name: str,
    fname: str | Path,
) -> tuple[str, int]:
    """Get a unique org node associated with a repository."""
    with Path(fname).open() as fl:
        in_node = False
        n_lines = 0
        lines = fl.readlines()
        start = None
        for i, line in enumerate(lines):
            node_level = get_node_level(line)
            tag = " " + repo_name.split("/")[1].lower()
            if (
                node_level
                and (f"{tag} " in line.lower() or f"{tag}-code" in line.lower())
                and ":gh:" in line
            ):
                in_node = True
                start = i
                level = node_level  # Number of *'s at the beginning of the line
                continue

            if in_node:
                n_lines += 1
                if get_node_level(line) == level:
                    break

        if start is not None:
            out = "".join(lines[start : start + n_lines])
            return out, level
        else:
            return None, None


def get_existing_tasks(node: str, repo: str) -> dict[int, str]:
    """Find issue/pr ids of tasks already in the task list."""
    ids = {}
    for line in node.split("\n"):
        if f"{repo.lower()}/issues/" in line.lower():
            logger.debug(f"Found /issues/ in line {line}")
            try:
                ids[int(line.split("/issues/")[-1].split("]")[0])] = line
            except ValueError:
                warnings.warn(
                    f"This line has formatting incompatible with gh2org: {line}",
                    stacklevel=2,
                )
        elif f"{repo.lower()}/pull/" in line.lower():
            logger.debug(f"Found /pull/ in line {line}")
            try:
                ids[int(line.split("/pull/")[-1].split("]")[0])] = line
            except ValueError:
                warnings.warn(
                    f"This line has formatting incompatible with gh2org: {line}",
                    stacklevel=2,
                )
    return ids


def convert_issue_list_to_org(
    issues: list[Issue],
    existing_tasks: dict[int, str],
    settings: dict,
    level: int,
    review_numbers: Collection[int] = (),
) -> str:
    """Convert your list of issues to an Org structure."""
    text = ""
    for issue in issues:
        if issue.number not in existing_tasks:
            priority = get_priority(issue, settings.get("priority", []))
            schedule = get_schedule(issue, settings.get("schedule", {}))
            text += issue_to_node_str(
                issue,
                priority,
                schedule,
                level + 1,
                review=issue.number in review_numbers,
            )

    return text


def issue_to_node_str(
    issue: Issue,
    priority: str | None,
    schedule: dt.datetime | None,
    level: int,
    *,
    review: bool = False,
):
    """Format a Github Issue as an org-mode node."""
    priority = "" if priority is None else f"[#{priority}]"
    # Break Org link delimiters with a zero-width space in user-provided titles.
    title = re.sub(r"\[(?=\[)", "[\u200b", " ".join(issue.title.splitlines()))
    if review:
        title = f"Review {title}"
    deadline = f"DEADLINE: <{schedule:%Y-%m-%d}>\n" if schedule else ""

    return (
        f"{'*' * level} TODO {priority} [[{issue.html_url}][{issue.repository.name}/"
        f"{issue.number}]]: {title}\n{deadline}"
    )


def find_closed_issues(existing_tasks: dict[int, str], issues: list[Issue]) -> str:
    """Find all the closed issues."""
    text = ""
    issue_ids = [issue.number for issue in issues]
    for task, description in existing_tasks.items():
        if (
            task not in issue_ids
            and "DONE" not in description
            and "CANCELLED" not in description
        ):
            text += f"#{task}: {description}\n"

    return text


def get_org_nodes(issues: dict) -> tuple[dict, dict]:
    """Get nodes in the org-file."""
    repo_cfg = get_repo_config()

    out = {}
    closers = {}

    for repo, issue_list in issues.items():
        node, level = get_org_node(repo, repo_cfg[repo]["org-file"])
        logger.debug(f"For repo {repo}, got node text:")
        logger.debug(node)

        if node is not None:
            existing = get_existing_tasks(node, repo)
            logger.debug(f"Existing Tasks: {existing}")
        else:
            existing = {}

        reviews = get_requested_reviews(repo) if repo_cfg[repo].get("reviews") else {}
        if reviews:
            # A PR can be both assigned to the user and awaiting their review.
            by_number = {issue.number: issue for issue in issue_list}
            by_number.update(reviews)
            issue_list = list(by_number.values())

        text = convert_issue_list_to_org(
            issue_list,
            existing_tasks=existing,
            settings=repo_cfg[repo],
            level=level or 0,
            review_numbers=reviews or (),
        )

        closers[repo] = (
            find_closed_issues(existing, issue_list) if reviews is not None else ""
        )

        out[repo] = text
    return out, closers
