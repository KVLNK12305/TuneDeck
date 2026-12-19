@'
## Summary
<!-- What does this PR change and why? -->

## Related Issues
<!-- e.g., Closes #12 -->

## Type of Change
- [ ] Bug fix (`type: bug`)
- [ ] New feature (`type: feature`)
- [ ] Protocol / RFCOMM wire layer (`area: protocol`)
- [ ] Controller API (`area: controller`)
- [ ] Docs / Chore / Tests (`type: docs`, `type: chore`, `type: test`)

## Testing & Hardware Verification
- [ ] Unit tests pass locally
- [ ] Tested on real JBL hardware (Model & firmware: )
- [ ] Verified behavior with / without `TUNEDECK_EXPERIMENTAL=1` (if applicable)
- [ ] Needs real hardware verification (`status: needs-hardware`)
'@ | Set-Content -Path ".github\PULL_REQUEST_TEMPLATE.md" -Encoding utf8
