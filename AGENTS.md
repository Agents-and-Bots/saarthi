# Rules for Agents

These rules apply to every AI agent working on Saarthi.

The files in `docs/` describe what to build. Start with [System Architecture](docs/architecture.md). If the code and the docs disagree, follow the docs. If the docs are unclear, ask the user instead of guessing.

## 1. Use two subagents for each feature

| Subagent | Job |
| :--- | :--- |
| **Builder** | Implements one feature and writes its tests. |
| **Verifier** | Checks that the feature works correctly and matches the docs. Reads the code, runs the tests and tries cases that could fail. Does not edit the code. |

- The verifier starts from the docs, not from the builder's summary.
- If the verifier finds a problem, the builder fixes it and the verifier checks again.
- A feature is complete only when the verifier approves it.

## 2. Test every testable feature

- Test the normal case, wrong input and actions by people without permission.
- Money code must also test uneven splits, refunds and repeated button taps.
- Use test data. Never place a real order or make a real payment in a test.
- Run all checks before each commit:

```bash
uv run pytest
uv run ruff check .
```

- Never remove or weaken a test just to make it pass. Report anything that could not be tested.

## 3. Commit and push regularly

- Work on a feature branch. Never push directly to `main` or to another person's branch.
- Make small commits, each with one clear purpose and passing checks.
- Push to the remote branch after each commit. Never force-push.

## 4. Open the pull request at the end

Open a pull request only when the features described in the docs are complete, tested and approved by the verifier. In the description, list what was built, how it was tested and any known limits.

## 5. Keep it minimal, secure and easy to understand

- **Minimal:** build only what the docs describe. Do not add extra features, or packages that are not needed.
- **Secure:** never commit or log passwords, tokens or personal data. Check permissions in code, and do not trust outside input. Follow the [security rules](docs/architecture.md#security-privacy--spending-rules).
- **Easy to understand:** use clear names and small functions. Add a comment only when the reason is not obvious.
