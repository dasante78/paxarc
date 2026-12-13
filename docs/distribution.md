# Alpha distributions

The supported test targets are Python 3.11+ and Node.js 20.3+. Node's optional SQLite defense needs Node 22.13+ on POSIX. Test that feature on Node 24. This alpha is evaluated against synthetic scenarios. Report regressions with the version and a minimal synthetic example. Use the [security policy](../SECURITY.md) for sensitive reports. The project has no guaranteed response window.

## Build from a reviewed checkout

Run the [integration checks](integration-checks.md) first. Use a fresh output directory for each release.

```sh
out=$(mktemp -d)
uv build --out-dir "$out"
uvx twine check --strict "$out"/*.whl "$out"/*.tar.gz
(cd sdk/js && npm pack --ignore-scripts --pack-destination "$out")
tar -tzf "$out"/*.tgz
```

Install the wheel and the npm archive in fresh environments outside the checkout. Run `paxarc bench --check` and import the JS root, fastify, models, contracts, recipe and pipeline entry points. Check both archives for the license and intended files.

## Maintainer release procedure

The Python workflow is manual and limited to main. Configure a [pending PyPI trusted publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/) for project paxarc, owner dasante78, repository paxarc, workflow publish-pypi.yml and environment pypi. Dispatch the reviewed version from Actions after the release checks pass. The publishing job downloads only the built artifacts and uses short-lived OIDC credentials.

For npm, verify write access to the paxarc scope, the current registry and the package name. Publish the reviewed archive with public access and the alpha tag. Preserve that tag until a stable release is approved. Check the registry metadata for both exact versions, then repeat the fresh install tests from the registries before advertising installation commands.
