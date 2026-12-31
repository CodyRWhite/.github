<h1 align="center">Template Check</h1>

<p align="center">
  <a href="https://github.com/CodyRWhite/.github/actions/workflows/checks.yml"><img alt="Checks" src="https://github.com/CodyRWhite/.github/actions/workflows/checks.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-2F519A"></a>
</p>

"It doesn't work" is a hard issue to help with. Template Check compares each pull request and issue with the templates of its
repository, and leaves one friendly comment that names what is missing. The template is the only rule, so there is no second
list to keep up to date.

> [!NOTE]
> Tried in a real public repository, on pull requests and issues. Still untried there: private repositories, pull requests from
> forks, and the closing after 14 days. Those have only run against a stand-in for GitHub.

## What Happens

| | Not filled in | After an edit that completes it |
|---|---|---|
| **Pull request** | The check fails, and a comment says what is missing | The check passes, and the comment says so |
| **Issue** | Label `needs info` and a comment | The label goes, and the comment says so |
| **Issue without an answer** | It closes after 14 days | It opens again by itself |

There is always just one comment. It's updated, never repeated.

## What Counts as Filled In

- **Headings** need text of their own. Hints in `<!-- -->`, the template's own lines, `TODO` or a bare `n/a` don't count.
- **Checklist lines** are ticked, or say why not: `- [ ] The tests pass (n/a: only the docs change)`.
- **Deleted** headings and lines count as missing. Code blocks and comments can't stand in for them.
- **Issues** need an answer in each required field of their form. An issue is compared with the form that shares the most fields
  with it. An issue without any form, for example one made with the API, gets a comment that lists the forms.

The template always comes from the **default branch**, so a pull request can't loosen its own rules.

## Using It

1. **Write the templates:** `.github/pull_request_template.md` with at least one `#` heading, and
   [issue forms](https://docs.github.com/en/communities/using-templates-to-encourage-useful-issues-and-pull-requests/syntax-for-issue-forms)
   in `.github/ISSUE_TEMPLATE/`. Turn blank issues off in its `config.yml`. A heading that holds only a checklist gets
   `<!-- no text needed -->` at the end of its line.
2. **Copy the workflows** from [examples/workflows](examples/workflows) to `.github/workflows/`.
3. **Pin them:** replace the zeros after each `@` with the full commit ID of this repository that you reviewed.
4. **Make it count:** once the workflow is on the default branch, add the check `template / pull request` to the required checks.

| Workflow | What it's for |
|---|---|
| [template-pull-request.yml](examples/workflows/template-pull-request.yml) | Pull requests |
| [template-issue.yml](examples/workflows/template-issue.yml) | Issues |
| [template-stale.yml](examples/workflows/template-stale.yml) | Closes incomplete issues, once a day. By hand it starts as a dry run |
| [template-validate.yml](examples/workflows/template-validate.yml) | Checks the templates themselves when a pull request changes them |

### Settings

They go under `with:` in the calling workflow.

| Name | In | Default | Meaning |
|---|---|---|---|
| `runs-on` | all | `ubuntu-latest` | The runner. For your own: `${{ vars.CI_RUNNER \|\| 'ubuntu-latest' }}` |
| `exempt-bots` | all but validate | `dependabot[bot]` | Bot accounts that need no filled in text, with commas between them |
| `template` | pull request | `.github/pull_request_template.md` | Path of the template |
| `days` | issue, stale | `14` | Days until an issue closes. Use the same number in both |
| `dry-run` | stale | `false` | Only say what would be done |

## How It Stays Safe

- **No foreign code.** The check never fetches the code of a pull request. It reads the description through the API, and no text gets
  into a command.
- **No special event.** The pull request workflow runs on the plain `pull_request`. GitHub gives a pull request from a fork no right
  to write, so it gets the list on the page of the run instead of a comment.
- **The pinned commit is what runs.** The shared workflow fetches the checker with `job.workflow_sha`, GitHub's name for the commit
  of the workflow file that defines the job. That is the commit you pinned, not the newest one. If it's unknown, the job stops.
- **Few rights.** Each job reads the repository, and writes only to pull requests or only to issues.
- **Accounts, not texts.** Bots are exempt by login and account type, and the checker recognizes its comment by its author.
- **No pass by accident.** If GitHub doesn't answer, or a template is missing or broken, the job fails and says so.

## What It Can't See

- **Changes to the check itself.** A pull request can edit the workflow that checks it. That shows in its diff, so look at changes
  in `.github/workflows` before a merge.
- **Whether it's true.** It sees that a box is ticked, not that the tests ran.
- **Whether it's good.** One word under a heading is enough.
- **Answers in comments.** The details belong in the text of the issue. A comment from the author does stop the closing, and a
  person decides then.
- **All of YAML.** Forms may use a small, clear part of it. Anything else is refused with its line number.
- **Older Markdown forms** for issues (`.md`), and headings that are underlined instead of starting with `#`.
- **Quiet public repositories.** GitHub turns scheduled workflows off after 60 days without activity.

## Trying It on Your Computer

It takes Python 3 and nothing else:

```sh
python3 -m unittest discover -s tests
python3 -I template_check validate PATH_TO_A_CHECKOUT
```

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT license](LICENSE)
