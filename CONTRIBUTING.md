# Contributing

GitHub shows this page for each repository of this account that has none of its own, so it holds for all of them.

Bug reports and ideas are welcome in the repository's issues. Please report security problems [in private](SECURITY.md) instead.

## Changes

1. Make a branch for one topic, such as `feature/short-name`.
2. Run the tests that the README names.
3. Open a pull request into the default branch, and fill in its template. Without a template, say what changes and how you
   tried it.

It can be merged when the checks pass and all comments are settled.

Never commit passwords, keys, tokens, or names and addresses of private machines.

## Changes to Template Check

In this repository, run all three:

```sh
python3 -m unittest discover -s tests
python3 -m unittest discover -s tools
python3 tools/check_repository.py
```

A new rule needs a test that fails without it. Other repositories pin a commit, so a change reaches them only when they move
their pin.
