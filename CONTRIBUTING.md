# Contributing to TuneDeck

Thanks for contributing to TuneDeck! To keep protocol, controller, and hardware testing organized, please follow these guidelines.

## Reporting Issues
Use the issue templates when opening a new issue so the right labels are applied automatically. We use four label groups:

- **`type:*`** — `type: bug`, `type: feature`, `type: chore`, `type: docs`, `type: test`, `type: experiment`
- **`priority:*`** — `priority: critical`, `priority: high`, `priority: medium`, `priority: low`
- **`status:*`** — `status: needs-triage`, `status: confirmed`, `status: in-progress`, `status: blocked`, `status: experimental`, `status: needs-hardware`, `status: stale`, `status: wontfix`
- **`area:*`** — `area: controller` (`HeadsetController` API), `area: protocol` (Airoha RACE / RFCOMM wire layer)

## Hardware & Experimental Testing
- Changes touching the **Airoha RACE / RFCOMM wire layer** (`area: protocol`) or unverified commands must be tested carefully.
- If a change requires `TUNEDECK_EXPERIMENTAL=1` and is not yet verified on physical hardware, mark the issue/PR with `status: experimental` and `status: needs-hardware`.
- Always include your **JBL device model** and **firmware version** in bug reports and test notes.

## Pull Requests
1. Keep PRs focused on a single bug, feature, or area.
2. Fill out the PR checklist completely—especially the hardware testing section.
3. Make sure local tests pass before requesting a review.
'@ | Set-Content -Path "CONTRIBUTING.md" -Encoding utf8
