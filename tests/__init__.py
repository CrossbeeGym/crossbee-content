import os

# On a GitHub runner warnings go to stdout as ::warning:: lines: the tests read stderr, and fixture warnings must not show
# up on the page of a real run. The one test of that format sets the variable itself.
os.environ.pop("GITHUB_ACTIONS", None)
