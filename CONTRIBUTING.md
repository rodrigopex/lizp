# Contributing to BVM and Lizp

## Design conformance

For changes to Lizp or BVM, compare the [implemented architecture](PROJECT.md)
with the [target design](spec/lizp-production-design.md). Use the
[decision register](spec/lizp-design-decisions.md) to identify requirements
and the [roadmap](spec/lizp-production-roadmap.md) to check scope.
Research is preserved in [Git](experimental/README.md), not shipped.

Before changing an agreed decision, announce the change, its evidence,
alternatives, impact and recommendation. Stop the affected work until the
maintainer explicitly agrees. Record the approval and updated acceptance
checks in the register before implementing it. A reviewer cannot waive this.

Complete the [PR checklist](.github/pull_request_template.md), including
for stacked PRs. Use “not applicable” with a reason rather than claiming
checks that did not run. Review the actual revision against each applicable
decision separately from functional correctness. Unapproved deviations
block integration. A draft PR or an accepted design is not permission to
merge.

## Commits

Use [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/):
`type(scope): summary`. Use scopes such as `bvm`, `lizp`, or `zephyr`
when they identify the affected area.

```text
feat(lizp): infer default entry signatures
fix(bvm): preserve state after a rejected invocation
docs(zephyr): document the trusted embedded build
```

Mark a breaking public change with `!` and include a `BREAKING CHANGE:`
footer explaining what changed and how to migrate. Use a conventional PR
title when it will become the squash commit message.

## Releases

Use [Semantic Versioning](https://semver.org/) with Git tags of the form
`v0.MINOR.PATCH`. The project stays below `1.0.0` until the maintainers
explicitly decide to declare a stable public API. For now, release bumps
are minor or patch only:

- **Patch** (`0.1.0` → `0.1.1`): backward-compatible fixes.
- **Minor** (`0.1.1` → `0.2.0`): new public functionality or breaking
  public changes. Document any breaking change in the release notes.

Not every commit needs a release. A `BREAKING CHANGE:` footer does not
authorize a `1.0.0` release. The project release version is separate from
[ISA v0](spec/isa-v0.md), [package v1](spec/package-v1.md) and the
[optional v2 sleep contract](PROJECT.md#native-calls-and-context); a
project version bump does not change an existing wire format.

Keep the CMake project version, README and [architecture](PROJECT.md)
in sync. Run the [validation checks](tests/README.md) on the source
archive as well as the working tree. `git archive` excludes `experimental/`,
Git metadata files and contributor instructions via `.gitattributes`;
release code and tests must not depend on them.
