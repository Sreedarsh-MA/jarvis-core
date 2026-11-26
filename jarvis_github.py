"""
JARVIS GitHub Automation Suite.

Provides local git operations (status, stage, commit, push) and remote GitHub
management (list repositories, inspect repo details, create repos, and auto-sync
learning exercises/projects to GitHub).
"""
import os
import sys
import subprocess
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PARENT_LAB_DIR = os.path.dirname(BASE_DIR)
LEARNING_DIR = os.path.join(PARENT_LAB_DIR, "Learning")

load_dotenv(os.path.join(BASE_DIR, ".env"))
TOKEN = os.getenv("GITHUB_TOKEN", "").strip()


def _get_github_client():
    if not TOKEN or TOKEN == "your_github_token_here":
        return None, "GitHub Token is not configured. Add a valid GITHUB_TOKEN to Jarvis_Core/.env."
    try:
        from github import Github, Auth
        try:
            auth = Auth.Token(TOKEN)
            client = Github(auth=auth)
        except Exception:
            client = Github(TOKEN)
        return client, None
    except Exception as e:
        return None, f"GitHub client initialization error: {e}"


def _run_git_cmd(args, cwd=None):
    target_cwd = cwd or PARENT_LAB_DIR
    try:
        res = subprocess.run(
            ["git"] + args,
            cwd=target_cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        out = (res.stdout or "").strip()
        err = (res.stderr or "").strip()
        return res.returncode, out, err
    except Exception as e:
        return -1, "", str(e)


def github_status(repo_path=None):
    """
    Check the git status of a local repository (defaults to AI_Learning_Lab).
    Shows branch name, tracked/untracked changes, and sync state with remote.
    """
    target = repo_path or PARENT_LAB_DIR
    if not os.path.exists(os.path.join(target, ".git")):
        return f"Error: '{target}' is not a git repository."

    code, branch, _ = _run_git_cmd(["branch", "--show-current"], cwd=target)
    code, status_out, _ = _run_git_cmd(["status", "-s"], cwd=target)
    _, sync_out, _ = _run_git_cmd(["status", "-sb"], cwd=target)

    summary = [f"Repository: {target}", f"Branch: {branch or 'HEAD'}"]
    if sync_out:
        first_line = sync_out.splitlines()[0]
        if "[" in first_line:
            summary.append(f"Remote Status: {first_line}")
    
    if not status_out:
        summary.append("Working tree clean. Nothing to commit.")
    else:
        lines = status_out.splitlines()
        summary.append(f"Changes ({len(lines)} file(s)):")
        for line in lines[:30]:
            summary.append(f"  {line}")
        if len(lines) > 30:
            summary.append(f"  ... and {len(lines) - 30} more files.")

    return "\n".join(summary)


def github_commit_push(commit_message, repo_path=None, files=None):
    """
    Stage specified files (or all changes if not specified), create a commit,
    and push to the configured remote tracking branch.
    """
    target = repo_path or PARENT_LAB_DIR
    if not os.path.exists(os.path.join(target, ".git")):
        return f"Error: '{target}' is not a git repository."

    msg = str(commit_message).strip()
    if not msg:
        return "Error: Commit message cannot be empty."

    # Stage changes
    if files:
        file_list = [f.strip() for f in str(files).split(",") if f.strip()]
        code, _, err = _run_git_cmd(["add"] + file_list, cwd=target)
    else:
        code, _, err = _run_git_cmd(["add", "-A"], cwd=target)

    if code != 0:
        return f"Git Add Error: {err}"

    # Commit
    code, out, err = _run_git_cmd(["commit", "-m", msg], cwd=target)
    if code != 0:
        if "nothing to commit" in (out + err).lower():
            return "Notice: Working tree clean. Nothing to commit."
        return f"Git Commit Error: {err or out}"

    commit_summary = out.splitlines()[0] if out else "Committed."

    # Push
    code, pout, perr = _run_git_cmd(["push"], cwd=target)
    if code != 0:
        return f"Committed: {commit_summary}\nWarning: Git Push Failed: {perr or pout}. Check network or upstream setup."

    return f"Success: {commit_summary}\nPushed to remote repository successfully."


def github_sync_learning(topic, file_name, code_content):
    """
    Automatically saves a student code exercise into AI_Learning_Lab/Learning/<topic>/<file_name>,
    then stages, commits, and pushes it to build the user's public portfolio.
    """
    try:
        topic_clean = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(topic).strip())
        fname_clean = os.path.basename(str(file_name).strip())
        if not fname_clean.endswith(".py") and not fname_clean.endswith(".md"):
            fname_clean += ".py"

        topic_dir = os.path.join(LEARNING_DIR, topic_clean)
        os.makedirs(topic_dir, exist_ok=True)
        file_path = os.path.join(topic_dir, fname_clean)

        with open(file_path, "w", encoding="utf-8") as f:
            f.write(code_content.strip() + "\n")

        rel_path = os.path.relpath(file_path, PARENT_LAB_DIR)
        commit_msg = f"Learn ({topic_clean}): Completed {fname_clean}"
        result = github_commit_push(commit_msg, repo_path=PARENT_LAB_DIR, files=rel_path)

        return (f"Saved exercise to: {rel_path}\n"
                f"Sync Result: {result}")
    except Exception as e:
        return f"Learning Sync Error: {e}"


def github_list_repos():
    """List repositories for the authenticated GitHub user."""
    client, err = _get_github_client()
    if err:
        return err

    try:
        user = client.get_user()
        repos = []
        for r in user.get_repos(sort="updated", direction="desc")[:20]:
            vis = "Private" if r.private else "Public"
            lang = r.language or "Various"
            desc = r.description or "No description"
            repos.append(f"• {r.name} [{vis}] - {lang}\n  URL: {r.html_url}\n  Desc: {desc}")
        
        header = f"GitHub User: {user.login} ({len(repos)} recent repos shown):"
        return header + "\n\n" + "\n\n".join(repos) if repos else f"User {user.login} has no repositories."
    except Exception as e:
        return f"GitHub API Error: {e}"


def github_search(query, sort="stars", max_results=5):
    """Search public GitHub repositories by keyword."""
    q = str(query or "").strip()
    if not q:
        return "Error: search query is required."
    sort = str(sort or "stars").strip().lower()
    if sort not in ("stars", "forks", "updated", "best-match"):
        sort = "stars"
    try:
        max_results = max(1, min(10, int(max_results)))
    except (TypeError, ValueError):
        max_results = 5

    headers = {"Accept": "application/vnd.github+json", "User-Agent": "JARVIS"}
    if TOKEN and TOKEN != "your_github_token_here":
        headers["Authorization"] = f"Bearer {TOKEN}"
    params = {"q": q, "per_page": max_results}
    if sort != "best-match":
        params["sort"] = sort
        params["order"] = "desc"

    try:
        import requests
        r = requests.get("https://api.github.com/search/repositories",
                         headers=headers, params=params, timeout=15)
        if r.status_code == 403:
            return "GitHub search error: rate limited. Add GITHUB_TOKEN to .env for a higher limit."
        if r.status_code != 200:
            return f"GitHub search error: HTTP {r.status_code}."
        items = r.json().get("items", [])
    except Exception as e:
        return f"GitHub search error: {e}"

    if not items:
        return f"No GitHub repositories matched '{q}'."
    lines = [f"GitHub repositories for '{q}' ({len(items)}):"]
    for i, repo in enumerate(items, 1):
        desc = (repo.get("description") or "").strip()
        if len(desc) > 110:
            desc = desc[:107] + "..."
        lines.append(f"{i}. {repo.get('full_name')} - {repo.get('stargazers_count', 0)} stars - "
                     f"{repo.get('language') or 'n/a'}")
        if desc:
            lines.append(f"   {desc}")
        lines.append(f"   {repo.get('html_url')}")
    return "\n".join(lines)


def github_repo_info(repo_name):
    """Get details for a specific repository (e.g. 'sreedarshma58.github.io')."""
    client, err = _get_github_client()
    if err:
        return err

    try:
        user = client.get_user()
        repo = user.get_repo(repo_name)
        info = [
            f"Repository: {repo.full_name}",
            f"Description: {repo.description or 'None'}",
            f"Default Branch: {repo.default_branch}",
            f"Stars: {repo.stargazers_count} | Forks: {repo.forks_count} | Open Issues: {repo.open_issues_count}",
            f"URL: {repo.html_url}",
            f"Created: {repo.created_at.strftime('%Y-%m-%d')} | Last Push: {repo.pushed_at.strftime('%Y-%m-%d %H:%M:%S')}",
        ]
        return "\n".join(info)
    except Exception as e:
        return f"Error fetching repo '{repo_name}': {e}"


def github_create_repo(name, description="", private=False, auto_init=True):
    """Create a new repository on GitHub for the authenticated user."""
    client, err = _get_github_client()
    if err:
        return err
    name = str(name).strip()
    if not name:
        return "Error: Repository name cannot be empty."
    try:
        priv = str(private).strip().lower() in ("true", "1", "yes", "y")
        repo = client.get_user().create_repo(
            name=name,
            description=str(description or "").strip(),
            private=priv,
            auto_init=auto_init,
        )
        return f"Created repository '{repo.full_name}' ({'Private' if repo.private else 'Public'}).\nURL: {repo.html_url}"
    except Exception as e:
        return f"GitHub API Error creating repo '{name}': {e}"


def github_create_issue(repo_name, title, body=""):
    """Open a new issue on the given repository (owner inferred as the authed user if omitted)."""
    client, err = _get_github_client()
    if err:
        return err
    title = str(title).strip()
    if not title:
        return "Error: Issue title cannot be empty."
    try:
        repo_full = repo_name if "/" in str(repo_name) else f"{client.get_user().login}/{repo_name}"
        repo = client.get_repo(repo_full)
        issue = repo.create_issue(title=title, body=str(body or "").strip())
        return f"Opened issue #{issue.number} on {repo_full}: '{issue.title}'\nURL: {issue.html_url}"
    except Exception as e:
        return f"GitHub API Error creating issue on '{repo_name}': {e}"


def github_init_and_push(folder_path, repo_name, description="", private=False):
    """
    Turn a local folder into a git repo (if needed), commit everything, create a
    matching GitHub repository, and push. Used to publish a project/portfolio in one step.
    """
    client, err = _get_github_client()
    if err:
        return err

    folder = os.path.abspath(str(folder_path).strip())
    if not os.path.isdir(folder):
        return f"Error: Folder not found: {folder}"
    repo_name = str(repo_name).strip()
    if not repo_name:
        repo_name = os.path.basename(folder)

    steps = []

    # 1. Create the remote repo first (fails early if name is taken / token lacks scope)
    try:
        priv = str(private).strip().lower() in ("true", "1", "yes", "y")
        remote = client.get_user().create_repo(
            name=repo_name, description=str(description or "").strip(),
            private=priv, auto_init=False,
        )
        steps.append(f"Created remote repo: {remote.html_url}")
    except Exception as e:
        return f"GitHub API Error creating repo '{repo_name}': {e}"

    # 2. Local git init (idempotent) + commit
    if not os.path.exists(os.path.join(folder, ".git")):
        code, _, e = _run_git_cmd(["init"], cwd=folder)
        steps.append("Initialized local git repository." if code == 0 else f"git init error: {e}")

    _run_git_cmd(["add", "-A"], cwd=folder)
    code, out, e = _run_git_cmd(["commit", "-m", f"Initial commit: {repo_name}"], cwd=folder)
    if code != 0 and "nothing to commit" not in (out + e).lower():
        return "\n".join(steps) + f"\nGit commit error: {e or out}"
    steps.append("Committed local files.")

    # 3. Wire remote + push
    _run_git_cmd(["remote", "remove", "origin"], cwd=folder)
    code, _, e = _run_git_cmd(["remote", "add", "origin", remote.clone_url], cwd=folder)
    if code != 0:
        return "\n".join(steps) + f"\nFailed to add remote: {e}"

    _, branch, _ = _run_git_cmd(["branch", "--show-current"], cwd=folder)
    branch = branch.strip() or "main"
    code, pout, perr = _run_git_cmd(["push", "-u", "origin", branch], cwd=folder)
    if code != 0:
        # Retry with 'main' in case local branch is 'master'
        _run_git_cmd(["branch", "-M", "main"], cwd=folder)
        code, pout, perr = _run_git_cmd(["push", "-u", "origin", "main"], cwd=folder)
    if code != 0:
        return "\n".join(steps) + f"\nGit push failed: {perr or pout}"

    steps.append(f"Pushed branch '{branch}' to origin.")
    steps.append(f"Success: {repo_name} is live at {remote.html_url}")
    return "\n".join(steps)
