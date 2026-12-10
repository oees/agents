---
description: Every change reaches the default branch through a pull request, rebase-only merges, no merge commits, no squashing, commits that stand alone
---

# Git

Default for OEES projects. A project opts out in its manifest. An opt-out changes only these instructions. The GitHub rules below still apply.

Every change reaches the default branch through a pull request. Never push to the default branch, not even a one-line fix. This also applies when your credentials can bypass the rules, as the credentials of an org owner can. If the project has a `staging` branch, follow the project's own instructions for it. Never force-push the `staging` branch.

Work on a short-lived branch. Detect the name of the default branch. Do not assume it. The project context names it, and Git reports it:

```bash
git rev-parse --abbrev-ref origin/HEAD   # e.g. origin/main
git fetch origin
git rebase origin/<default-branch>
```

Look for new commits on the target branch before you work. Do this at the start of each session and when you resume a task. Also do it before you open or update a pull request. Run `git fetch origin`, then `git log --oneline HEAD..origin/<target-branch>`. The target branch is the base of the pull request. It is the default branch, unless the project's own instructions name another branch, for example `staging`.

If there are new commits, rebase onto `origin/<target-branch>` before you change code. Commit or stash your work first. If the rebase has conflicts, run `git rebase --abort`. Then stop and tell the human. Do not push after the rebase. A force-push of a branch that is already on the remote is an externally visible action, so it needs the permission of the human (conduct rule).

To keep the branch current, rebase it onto the target branch. Never merge the target branch into it. After a rebase, you can force-push your own feature branch with the human's permission. Use `git push --force-with-lease` for this. Never force-push the default branch or rewrite its history.

Rebase and merge is the only merge method. Every OEES repository turns off merge commits and squash merges, with no exception for a project. Every commit lands on the default branch as you wrote it. So make each commit good in itself: one logical change that builds and passes on its own. Tidy the commits of the branch before review, not at merge time.

A human reviews and merges the pull request. An agent never merges or approves a pull request. An agent never enables auto-merge.

Hooks run on every Git command, as the conduct rule requires. If a hook fails, fix the cause. Then rerun the hook and the affected checks before you try again.
