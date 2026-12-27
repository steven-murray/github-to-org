"""Review requests in the Org task list."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from click.testing import CliRunner
from github import GithubException


@pytest.fixture
def project(tmp_path, monkeypatch):
    # Configuration and the GitHub client are initialized at import time.
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".ghorg").write_text('[settings]\ngh-user = "me"\ngh-key = "test"\n')
    with patch("github.Github"):
        from github_to_org import github, org

    path = tmp_path / "work.org"
    path.write_text("* project :gh:\n** Existing tasks\n* Next :gh:\n")
    settings = {"org-file": path, "reviews": True}
    monkeypatch.setattr(org, "get_repo_config", lambda: {"owner/project": settings})
    client = Mock()
    client.withLazy.return_value = client
    monkeypatch.setattr(github, "gh", client)
    monkeypatch.setattr(github, "user", SimpleNamespace(login="me"))
    client.search_issues.return_value = []
    return org, client, settings


def pull(number, reviewer="me"):
    issue = SimpleNamespace(
        number=number,
        title="Update docs",
        html_url=f"https://github.com/owner/project/pull/{number}",
        repository=SimpleNamespace(name="project"),
        created_at=datetime(2026, 1, 5),
        pull_request=True,
        requested_reviewers=[SimpleNamespace(login=reviewer)],
    )
    issue.as_issue = lambda: issue
    return issue


def test_review_only_and_assigned_pr_appear_once(project):
    org, client, _ = project
    client.get_repo.return_value.get_pulls.return_value = [pull(3), pull(4)]
    tasks, _ = org.get_org_nodes({"owner/project": [pull(3), pull(5)]})
    client.get_repo.return_value.get_pulls.assert_called_once_with(state="open")
    client.search_issues.assert_not_called()
    text = tasks["owner/project"]
    assert text.count("Review Update docs") == 2
    assert text.count("/pull/3]") == 1
    assert "/pull/4]" in text
    assert "project/5]]: Update docs" in text


def test_existing_review_is_neither_new_nor_closed(project):
    org, client, settings = project
    settings["org-file"].write_text(
        "* project :gh:\n** TODO [[https://github.com/owner/project/pull/3][review]]\n"
        "* Next :gh:\n"
    )
    client.get_repo.return_value.get_pulls.return_value = [pull(3)]
    tasks, closed = org.get_org_nodes({"owner/project": []})
    assert not tasks["owner/project"]
    assert not closed["owner/project"]


def test_cli_preserves_the_org_link(project, monkeypatch):
    from github_to_org import cli

    _, client, _ = project
    client.get_repo.return_value.get_pulls.return_value = [pull(3)]
    monkeypatch.setattr(cli, "get_all_github_issues", lambda *_: {"owner/project": []})
    result = CliRunner().invoke(cli.main, ["write"])
    assert result.exit_code == 0
    link = "[[https://github.com/owner/project/pull/3][project/3]]"
    assert f"{link}: Review Update docs" in result.output


def test_configured_review_deadline(project):
    from github_to_org.schedules import user

    org, client, settings = project
    settings["schedule"] = {"pr_review": {"deadline": 2}}
    request = pull(3)
    request.as_pull_request = Mock()
    request.as_pull_request.return_value.get_review_requests.return_value = ([user], [])
    client.get_repo.return_value.get_pulls.return_value = [request]
    tasks, _ = org.get_org_nodes({"owner/project": []})
    assert "Review Update docs\nDEADLINE: <2026-01-07>\n" in tasks["owner/project"]


def test_no_extra_lookup_by_default(project):
    org, client, settings = project
    del settings["reviews"]
    tasks, _ = org.get_org_nodes({"owner/project": [pull(3)]})
    client.get_repo.assert_not_called()
    assert "project/3]]: Update docs" in tasks["owner/project"]


def test_pending_reviews_beyond_search_limit(project):
    org, client, _ = project
    client.get_repo.return_value.get_pulls.return_value = (
        pull(n, "someone-else" if n == 1 else "ME") for n in range(1, 1003)
    )
    tasks, _ = org.get_org_nodes({"owner/project": []})
    text = tasks["owner/project"]
    assert text.count("Review Update docs") == 1001
    assert "/pull/1]" not in text
    assert "/pull/1002]" in text


def test_review_lookup_failure_keeps_issues_and_skips_closures(project):
    org, client, settings = project
    settings["org-file"].write_text(
        "* project :gh:\n** TODO [[https://github.com/owner/project/pull/7][old]]\n"
        "* Next :gh:\n"
    )
    client.get_repo.return_value.get_pulls.side_effect = GithubException(403, {}, {})
    tasks, closed = org.get_org_nodes({"owner/project": [pull(3)]})
    assert "/pull/3]" in tasks["owner/project"]
    assert not closed["owner/project"]


def test_title_stays_plain_text_on_one_line(project):
    org, _, _ = project
    issue = pull(3)
    issue.title = "See [[notes][here]]\r\n* New heading"
    text = org.issue_to_node_str(issue, None, None, 2, review=True)
    assert text.count("[[") == 1
    assert len(text.splitlines()) == 1
    assert "notes" in text
