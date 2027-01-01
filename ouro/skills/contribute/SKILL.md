---
description: How to prepare a change for a project that belongs to someone else. Use it for open-source contributions, for work on someone else's issue, or when asked to prepare a pull request.
when: open-source project, open source project, someone else's, contribut*, pull request, upstream
---
The maintainers have little time and don't know you. The change should be small, easy to check and look like their own code.

1. **Read their rules first:** CONTRIBUTING.md (also in .github/ or docs/), the pull request template in .github/, and what the README says about development. Look for: rules about AI-made changes, how to claim an issue, what to do before a pull request (such as joining a chat), branch, changelog, tests, formatting, sign-off. If they don't accept help from AI, stop and tell the user.
2. **Check that the work is still needed.** Issues often stay open after they are fixed. Find the code the issue is about and make sure the problem is still there. If it is already fixed, stop and tell the user. Ask the user to look on the issue's page for an open pull request or someone who has claimed it, unless they already did.
3. **Look at how they do it:** `git log --oneline -15` for the style of commit messages, and the code and tests around the place you'll change.
4. **Change only what the issue needs.** No reformatting, renaming, new dependencies or fixes of other things. If you notice something else, mention it to the user instead.
5. **Add what they ask for:** a test where they keep such tests, a changelog entry in the form and place of the others, documentation if behavior changes.
6. **Run what their CI runs:** look in .github/workflows, tox.ini, noxfile.py, Makefile or package.json for the test and lint commands. Run those that are installed, and say which you couldn't run.
7. **Read your own diff** with `git diff`. Every line has to be needed for this change.
8. **Write the text for the user**, following their template if there is one:
   - a title in the style of their commits
   - what was wrong, what you changed and why this way, and how it was tested; "Fixes #12" if there is an issue
   - that an AI tool helped, if their rules ask for it

Don't commit, push, open a pull request or write a comment unless the user asked for exactly that. The user is responsible for the change, so remind them to read and understand it before they send it.
