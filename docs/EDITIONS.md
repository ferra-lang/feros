# Custom editions

FerOS is one source tree; an edition is a declaration
(`editions/<name>.toml`) listing the kernel modules and
user-space packages for that image (FEROS.md §17). Four
templates ship in `editions/`:

| Template  | Modules | Packages | What it is |
|-----------|---------|----------|------------|
| `minimal` | 6 (required only) | 3 | shell + hello + sh, no networking/GPU; boots to the recovery shell |
| `server`  | 8 | 26 | kernel + shell + networking + web/SSH servers, no GUI (the default build) |
| `desktop` | 9 | 29 | Server plus virtio-gpu, display server and desktop shell |
| `dev`     | 9 | 32 | Server + Desktop + crashy + `/bin/mkimage` (on-device image builder, docs/SELFBUILD.md) |

`python3 tools/edition.py templates` lists them with live
counts. Build any template or saved declaration with:

```
./scripts/build.sh minimal        # -> build/minimal/
./scripts/build.sh dev            # -> build/dev/
./scripts/build.sh my.toml        # -> build/my/
```

Artifacts are `feros-<edition>.elf/.img/.iso` plus
`edition-manifest.txt` and `edition.toml` in the output
directory; only the default Server build writes the legacy
`build/feros.elf` / `build/test-disk.img` paths.

## Making a custom edition

```
python3 tools/edition.py new minimal my.toml     # saved declaration
python3 tools/edition.py add my.toml setup sshd  # deps auto-added
python3 tools/edition.py remove my.toml hello
python3 tools/edition.py show my.toml
python3 tools/edition.py validate my.toml
./scripts/build.sh my.toml
```

Rules (enforced by `tools/edition.py` against the registry
in `tools/packages.py`, the same checks the build runs):

- **Add** auto-adds dependencies transitively, across the
  package/module boundary: `add setup` also adds `login`
  (and `sh` if missing); `add httpd` also adds the
  `networking` and `virtio-net` kernel modules. Unknown
  names are errors; adding a declared component is a no-op.
- **Remove** is blocked when other declared components
  require the target, and the error names the dependents:
  `cannot remove sh: required by login, setup`. Remove the
  dependents first, or pass `--force` to remove them too
  (each is warned about). Removing `httpd`/`networking`
  while `httpd_autostart = true` is likewise blocked;
  `--force` also turns autostart off.
- **Required components** (kernel modules `serial`, `timer`,
  `keyboard`, `virtio-blk`, `ferfs`, `vfs`, and the `shell`
  package) cannot be removed.
- Every edit is validated before it is saved; a failed edit
  leaves the declaration file untouched. `new` refuses to
  overwrite an existing file and defaults the edition name
  to the output file's basename (`--name X` overrides).
- The saved declaration is canonical TOML in the template
  format, so it can be hand-edited, diffed and rebuilt.
  Every built image carries its declaration at
  `/etc/edition.toml` and the manifest at `/etc/edition`.

A lighter image is a smaller declaration (fewer packages
built and installed; kernel modules gate initialisation —
optional-module code stays in the kernel image because
Ferra freestanding has no dead-code elimination, see
FEROS.md §17.1). A heavier image adds packages/modules the
same way, up to the `dev` template and beyond (every
registry package can be declared).

## On-device

Systems that include `/bin/mkimage` (the `dev` template)
can validate and assemble an edition image on FerOS itself,
including `--packages`/`--name` overrides of the installed
declaration — see docs/SELFBUILD.md for what that does and
does not rebuild (packages yes, kernel no).

## Gate

`tests/qemu/custom-edition.sh` exercises the host workflow
(new/add/remove/block/force/unknown/required), validates
all four templates, builds the `minimal` template and a
saved custom declaration, and boots the minimal image in
QEMU (recovery shell, `/bin/hello`, `/etc/edition`).
