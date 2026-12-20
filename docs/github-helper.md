# GitHub helper

Add a label to an issue, and Ouro opens a pull request that fixes it, with a [proof](how-it-works.md#proving-bug-fixes). It runs on GitHub's own machines, which are free for public repositories.

## Set it up

**1. Add your key.** In your repository: *Settings → Secrets and variables → Actions → New repository secret*. Name it `NVIDIA_API_KEY` ([free key](https://build.nvidia.com)). `OPENROUTER_API_KEY` works as well.

**2. Let it open pull requests.** *Settings → Actions → General → Workflow permissions*: tick *Allow GitHub Actions to create and approve pull requests*. Without this, Ouro pushes a branch and comments with a link to open the pull request yourself.

**3. Create a label** named `ouro` under *Issues → Labels*.

**4. Add this file** as `.github/workflows/ouro.yml` on your default branch:

```yaml
name: ouro
on:
  issues:
    types: [labeled]
permissions:
  contents: write
  issues: write
  pull-requests: write
jobs:
  ouro:
    uses: switin2006/ouro/.github/workflows/fix-issue.yml@main
    with:
      setup: pip install -r requirements.txt pytest
    secrets:
      NVIDIA_API_KEY: ${{ secrets.NVIDIA_API_KEY }}
```

Now label an issue. Ouro answers with a pull request, or with a comment that says why it changed nothing.

| Option | Default | Purpose |
|---|---|---|
| `setup` | installs `requirements.txt` and the project itself, if present | Commands that install the project and its test tools |
| `image` | Python 3.12 with pytest | Another container image, for example `node:22`. It needs git and bash and must be based on Debian, Ubuntu or another system with glibc |
| `label` | `ouro` | The label that starts it |
| `minutes` | `20` | How long Ouro may work |
| `ouro-ref` | `main` | The version of Ouro. For a fixed version, put the same commit here and after the `@` in `uses` |

## How it stays safe

Anyone can write an issue, and it may contain instructions meant to trick the model. So the work is split: **the part that runs the model's commands can't change your repository, and the part that can never runs them.**

```mermaid
flowchart LR
    L([Label]) --> F
    subgraph F["fix: can only read"]
        S[Install the project<br>internet, no secrets] --> W[Ouro works<br>no internet, no key]
        W --> C[Repeat the proof<br>fresh container]
    end
    F -->|patch + report| P
    subgraph P["publish: can write"]
        K[Check the patch] --> R([Pull request])
    end
```

- **Only people with write access can start it.** Ouro gets the issue as it was when the label was added, so a later edit can't slip in. Comments aren't used.
- **The container has no internet and no key.** It can only reach a small proxy, which holds the key and forwards chat requests for one model.
- **The proof is repeated** in a fresh container: with the new test alone it has to fail, with the whole change it has to pass. Otherwise the pull request says "Not proven".
- **Some changes are never published:** files under `.github/`, `CODEOWNERS`, git settings, `.env` files, links, submodules, binary files and very large changes.
- **The model's text is made harmless:** it can't mention people, close other issues, load images or hide HTML.
- **Nothing is merged automatically.** Read the change, because it can still be wrong or subtly harmful.

## Good to know

- If you have a workflow that tests pull requests, GitHub waits for your approval before it runs on Ouro's. Look at the change first, then click *Approve workflows to run* on the pull request.
- The commit carries the name of the person who added the label.
- To try again, remove the label and add it again. Each run opens its own pull request.
- The result of each run (`patch.diff` and `report.json`) is kept for 7 days on the run's page.
- Issues are sent to the model provider, along with the parts of your code the model reads. Don't use it on code that has to stay private.

## Try it locally

With Docker running and a key in `.env`:

```bash
python helper/fix.py --repo path/to/checkout --event event.json --out result
```

`event.json` needs only `{"issue": {"title": "...", "body": "..."}}`. The result is a patch and a report; nothing is published.
