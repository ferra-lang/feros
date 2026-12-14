#!/usr/bin/env python3
"""edition.py — FerOS edition declarations (FEROS.md §17, Phase B;
package layout §17.1).

An edition is a TOML declaration (editions/<name>.toml) listing the
kernel modules and user-space packages for that image. The registry
of known names, their package directories and their dependencies
lives in tools/packages.py; every package directory carries a
ferra.toml, and this tool checks the two agree (name, version,
declared dependencies) for every component an edition selects.

  edition.py validate <decl.toml>
      Validate only. Exit 0 = valid; exit 1 = unknown/duplicate/
      missing-required/dependency/ferra.toml error, with the
      offending name in the message.
  edition.py emit-shell <decl.toml>
      Validate, then print shell assignments scripts/build.sh
      evals: EDITION_NAME, EDITION_MODULES, EDITION_PACKAGES
      (space lists of declared names), EDITION_PACKAGE_DIRS
      (package directory per EDITION_PACKAGES entry, same order;
      "shell" maps to services/supervisor and is not built),
      EDITION_KERNEL_PACKAGES (kernel-side packages assembled
      into the kernel source), EDITION_PLANNED (always empty —
      nothing is planned/MISSING since Phase E),
      EDITION_HTTPD_AUTOSTART (true/false), EDITION_NET.
  edition.py generate-kernel <decl.toml> <out.fer>
      Validate, then assemble the kernel source from the package
      fragments in tools/packages.py KERNEL_FRAGMENTS order and
      rewrite the EDITION_* config constants from the declaration.
      Assembling every fragment reproduces the pre-restructure
      kernel/main.fer byte for byte; the declaration selects what
      the kernel initialises/runs (EDITION_NET=false: virtio-net +
      TCP/IP never initialised; EDITION_GPU: virtio-gpu/input;
      httpd_autostart). Optional-module fragments stay in the
      image — Ferra freestanding has no separate compilation or
      dead-code elimination to exclude them (FEROS.md §17.1);
      they are not initialised or run. Declared user packages, by
      contrast, are genuinely selected: build.sh builds and
      installs only those, from their package directories.
  edition.py new <template> <out.toml> [--name X]
      Create a saved custom edition declaration from a
      template (editions/<template>.toml: minimal, server,
      desktop, dev) or a declaration path.
  edition.py add <decl.toml> <name>...
      Add packages/modules in place, auto-adding their
      dependencies (transitively). Unknown names are errors.
  edition.py remove <decl.toml> [--force] <name>...
      Remove packages/modules in place. Removing a component
      others require is blocked, listing the dependents;
      --force removes the dependents too (with warnings).
      Required components cannot be removed.
  edition.py show <decl.toml>
      Print the declaration summary.
  edition.py templates
      List the edition templates in editions/.
  edition.py manifest <decl.toml>
      Validate, then print the edition manifest text installed as
      /etc/edition in the FerFS image (also saved next to the
      build artifacts), including the selected package paths.

Registry statuses (tools/packages.py): required components every
edition must declare; optional components may be omitted.
"""
import os
import re
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from packages import PACKAGES, KERNEL_FRAGMENTS, by_edition_name, edition_name

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


class EditionError(Exception):
    pass


def check_ferra_toml(pkg):
    """The package's ferra.toml must exist and agree with the
    registry: [package] name/version and exactly the declared
    [dependencies] (by ferra.toml package name)."""
    info = PACKAGES[pkg]
    path = os.path.join(ROOT, info["dir"], "ferra.toml")
    try:
        with open(path, "rb") as f:
            decl = tomllib.load(f)
    except FileNotFoundError:
        raise EditionError(
            f"package '{pkg}': {info['dir']}/ferra.toml is missing")
    except tomllib.TOMLDecodeError as e:
        raise EditionError(f"{path}: invalid TOML: {e}")
    want_name = info.get("toml", pkg)
    got_name = decl.get("package", {}).get("name")
    if got_name != want_name:
        raise EditionError(
            f"{path}: [package] name is {got_name!r}, registry "
            f"(tools/packages.py) says {want_name!r} for '{pkg}'")
    if not decl.get("package", {}).get("version"):
        raise EditionError(f"{path}: [package] version is missing")
    want_deps = {PACKAGES[d].get("toml", d) for d in info["deps"]}
    got_deps = set(decl.get("dependencies", {}))
    if got_deps != want_deps:
        raise EditionError(
            f"{path}: [dependencies] {sorted(got_deps)} != registry "
            f"dependencies {sorted(want_deps)} for package '{pkg}'")
    for dep_name, dep in decl.get("dependencies", {}).items():
        dep_path = dep.get("path") if isinstance(dep, dict) else None
        if not dep_path or not os.path.isfile(
                os.path.join(ROOT, info["dir"], dep_path, "ferra.toml")):
            raise EditionError(
                f"{path}: dependency '{dep_name}' path {dep_path!r} "
                f"does not resolve to a package directory")


def load(path):
    try:
        with open(path, "rb") as f:
            decl = tomllib.load(f)
    except FileNotFoundError:
        raise EditionError(f"edition declaration not found: {path}")
    except tomllib.TOMLDecodeError as e:
        raise EditionError(f"{path}: invalid TOML: {e}")

    ed = decl.get("edition", {})
    name = ed.get("name", "")
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise EditionError(f"{path}: [edition] name must match {NAME_RE.pattern}")
    modules = decl.get("kernel", {}).get("modules")
    packages = decl.get("packages", {}).get("include")
    if not isinstance(modules, list) or not all(isinstance(m, str) for m in modules):
        raise EditionError(f"{path}: [kernel] modules must be a list of strings")
    if not isinstance(packages, list) or not all(isinstance(p, str) for p in packages):
        raise EditionError(f"{path}: [packages] include must be a list of strings")
    autostart = decl.get("services", {}).get("httpd_autostart", False)
    if not isinstance(autostart, bool):
        raise EditionError(f"{path}: [services] httpd_autostart must be true/false")
    for section in decl:
        if section not in ("edition", "kernel", "packages", "services"):
            raise EditionError(f"{path}: unknown section [{section}]")

    def check(names, kind, label):
        seen = set()
        for n in names:
            if n in seen:
                raise EditionError(f"{path}: duplicate {label} '{n}'")
            seen.add(n)
            if by_edition_name(n, kind) is None:
                known = ", ".join(sorted(
                    edition_name(p) for p, i in PACKAGES.items()
                    if i["kind"] == kind))
                raise EditionError(
                    f"{path}: unknown {label} '{n}' (known {label}s: {known})")
        for pkg, info in PACKAGES.items():
            if info["kind"] == kind and info.get("status") == "required" \
                    and edition_name(pkg) not in seen:
                raise EditionError(
                    f"{path}: required {label} '{edition_name(pkg)}' "
                    f"is not declared")
        return seen

    mod_set = check(modules, "module", "kernel module")
    pkg_set = check(packages, "program", "package")

    # Dependencies: a declared component's requirements must also
    # be declared.
    declared = mod_set | pkg_set
    for names, kind, label in ((modules, "module", "kernel module"),
                               (packages, "program", "package")):
        for n in names:
            info = PACKAGES[by_edition_name(n, kind)]
            for req in info["requires"]:
                if req not in declared:
                    raise EditionError(
                        f"{path}: {label} '{n}' requires '{req}', "
                        f"which is not declared")
    if autostart and "httpd" not in pkg_set:
        raise EditionError(
            f"{path}: httpd_autostart=true requires the httpd package")
    if autostart and "networking" not in mod_set:
        raise EditionError(
            f"{path}: httpd_autostart=true requires the networking module")

    # Every selected component — plus the always-assembled
    # kernel-side packages — must be a real package directory
    # whose ferra.toml agrees with the registry.
    selected = [by_edition_name(m, "module") for m in modules] + \
               [by_edition_name(p, "program") for p in packages]
    kernel_pkgs = []
    for pkg, _frag in KERNEL_FRAGMENTS:
        if pkg not in kernel_pkgs:
            kernel_pkgs.append(pkg)
    for pkg in dict.fromkeys(selected + kernel_pkgs):
        check_ferra_toml(pkg)
    for _pkg, frag in KERNEL_FRAGMENTS:
        if not os.path.isfile(os.path.join(ROOT, frag)):
            raise EditionError(f"kernel fragment missing: {frag}")

    return {
        "name": name,
        "description": ed.get("description", ""),
        "modules": modules,
        "packages": packages,
        "package_dirs": [PACKAGES[by_edition_name(p, "program")]["dir"]
                         for p in packages],
        "kernel_packages": kernel_pkgs,
        "planned": [],
        "httpd_autostart": autostart,
        "net": "networking" in mod_set and "virtio-net" in mod_set,
        "gpu": "virtio-gpu" in mod_set,
    }


def manifest(ed):
    lines = [
        f"FerOS edition: {ed['name']}",
        f"description: {ed['description']}",
        "kernel modules: " + " ".join(ed["modules"]),
        "packages: " + " ".join(ed["packages"]),
        "package paths: " + " ".join(
            f"{p}={d}" for p, d in zip(ed["packages"], ed["package_dirs"])),
        "kernel packages: " + " ".join(ed["kernel_packages"]),
        f"httpd_autostart: {str(ed['httpd_autostart']).lower()}",
    ]
    return "\n".join(lines) + "\n"


def generate_kernel(ed, out_path):
    parts = []
    for _pkg, frag in KERNEL_FRAGMENTS:
        with open(os.path.join(ROOT, frag)) as f:
            parts.append(f.read())
    src = "".join(parts)
    subs = [
        (r'const EDITION_NAME: &str = "[^"]*";',
         f'const EDITION_NAME: &str = "{ed["name"]}";'),
        (r"const EDITION_NET: bool = (?:true|false);",
         f"const EDITION_NET: bool = {str(ed['net']).lower()};"),
        (r"const EDITION_HTTPD_AUTOSTART: bool = (?:true|false);",
         "const EDITION_HTTPD_AUTOSTART: bool = "
         f"{str(ed['httpd_autostart']).lower()};"),
        (r"const EDITION_GPU: bool = (?:true|false);",
         f"const EDITION_GPU: bool = {str(ed['gpu']).lower()};"),
    ]
    for pat, repl in subs:
        src, n = re.subn(pat, repl, src, count=1)
        if n != 1:
            raise EditionError(
                f"config constant matching /{pat}/ not found exactly "
                f"once in the assembled kernel fragments — "
                f"kernel/src/boot.fer and tools/edition.py are out of sync")
    frag_list = "".join(f"//   {frag}\n" for _p, frag in KERNEL_FRAGMENTS)
    header = (f"// GENERATED by tools/edition.py from the '{ed['name']}' "
              f"edition declaration — do not edit;\n"
              f"// assembled from the package fragments below (in order), "
              f"edit those instead:\n" + frag_list)
    with open(out_path, "w") as f:
        f.write(header + src)


# ---- custom editions: templates, add/remove with deps ----
TEMPLATES = ("minimal", "server", "desktop", "dev")


def render_decl(name, description, modules, packages, autostart,
                origin):
    def lst(names):
        if not names:
            return "[]"
        inner = ",\n    ".join(f'"{n}"' for n in names)
        return "[\n    " + inner + ",\n]"
    desc = description.replace('"', "'")
    return (
        f"# FerOS custom edition declaration ({origin}).\n"
        f"# Edit with tools/edition.py add/remove, validate with\n"
        f"# tools/edition.py validate, build with\n"
        f"# ./scripts/build.sh <this-file>. See docs/EDITIONS.md.\n\n"
        f"[edition]\nname = \"{name}\"\n"
        f"description = \"{desc}\"\n\n"
        f"[kernel]\nmodules = {lst(modules)}\n\n"
        f"[packages]\ninclude = {lst(packages)}\n\n"
        f"[services]\nhttpd_autostart = "
        f"{str(autostart).lower()}\n")


def save_decl(path, name, description, modules, packages,
              autostart, origin):
    """Validate the candidate declaration, then write it.
    The file at `path` is untouched when validation fails."""
    import tempfile
    text = render_decl(name, description, modules, packages,
                       autostart, origin)
    fd, tmp = tempfile.mkstemp(suffix=".toml",
                               dir=os.path.dirname(
                                   os.path.abspath(path)))
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        ed = load(tmp)  # raises EditionError when invalid
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return ed


def kind_of(name):
    if by_edition_name(name, "program") is not None:
        return "program"
    if by_edition_name(name, "module") is not None:
        return "module"
    return None


def requires_of(name):
    kind = kind_of(name)
    if kind is None:
        return []
    return list(PACKAGES[by_edition_name(name, kind)]["requires"])


def is_required(name):
    kind = kind_of(name)
    if kind is None:
        return False
    return PACKAGES[by_edition_name(name, kind)].get(
        "status") == "required"


def cmd_new(argv):
    if len(argv) < 4:
        print("usage: edition.py new <template> <out.toml> "
              "[--name X]", file=sys.stderr)
        return 2
    template, out = argv[2], argv[3]
    name = None
    rest = argv[4:]
    while rest:
        if rest[0] == "--name" and len(rest) > 1:
            name = rest[1]
            rest = rest[2:]
        else:
            print(f"unknown option: {rest[0]}", file=sys.stderr)
            return 2
    src = template
    if not os.path.isfile(src):
        src = os.path.join(ROOT, "editions", f"{template}.toml")
    if not os.path.isfile(src):
        raise EditionError(
            f"unknown template '{template}' (templates: "
            f"{', '.join(TEMPLATES)}, or a declaration path)")
    if os.path.exists(out):
        raise EditionError(f"{out} already exists; not overwriting")
    ed = load(src)
    if name is None:
        base = os.path.basename(out)
        name = base[:-5] if base.endswith(".toml") else base
    if not NAME_RE.match(name):
        raise EditionError(
            f"edition name '{name}' must match {NAME_RE.pattern} "
            f"(pass --name)")
    saved = save_decl(out, name, ed["description"], ed["modules"],
                      ed["packages"], ed["httpd_autostart"],
                      f"from template '{template}'")
    print(f"created {out}: edition '{saved['name']}' "
          f"({len(saved['modules'])} kernel modules, "
          f"{len(saved['packages'])} packages)")
    return 0


def cmd_add(argv):
    if len(argv) < 4:
        print("usage: edition.py add <decl.toml> <name>...",
              file=sys.stderr)
        return 2
    path, names = argv[2], argv[3:]
    ed = load(path)
    modules = list(ed["modules"])
    packages = list(ed["packages"])
    added = []

    def add_one(name, why):
        kind = kind_of(name)
        if kind is None:
            raise EditionError(f"unknown package/module '{name}'")
        lst = modules if kind == "module" else packages
        if name in lst:
            if why is None:
                print(f"already declared: {name}")
            return
        # Dependencies first, so the saved order stays sane.
        for req in requires_of(name):
            add_one(req, name)
        lst.append(name)
        added.append(name)
        if why is not None:
            print(f"added dependency {name} (required by {why})")
        else:
            print(f"added {name}")

    for name in names:
        add_one(name, None)
    if not added:
        print("nothing to add")
        return 0
    save_decl(path, ed["name"], ed["description"], modules,
              packages, ed["httpd_autostart"], "edited in place")
    print(f"saved {path}: {len(modules)} kernel modules, "
          f"{len(packages)} packages")
    return 0


def cmd_remove(argv):
    args = argv[2:]
    force = "--force" in args
    args = [a for a in args if a != "--force"]
    if len(args) < 2:
        print("usage: edition.py remove <decl.toml> [--force] "
              "<name>...", file=sys.stderr)
        return 2
    path, names = args[0], args[1:]
    ed = load(path)
    modules = list(ed["modules"])
    packages = list(ed["packages"])
    autostart = ed["httpd_autostart"]
    declared = modules + packages
    for name in names:
        if kind_of(name) is None:
            raise EditionError(f"unknown package/module '{name}'")
        if name not in declared:
            raise EditionError(f"'{name}' is not declared in {path}")
        if is_required(name):
            raise EditionError(
                f"'{name}' is a required component and cannot "
                f"be removed")
    # Dependents: declared components that (transitively)
    # require a removal target.
    targets = set(names)
    dependents = set()
    changed = True
    while changed:
        changed = False
        for comp in declared:
            if comp in targets or comp in dependents:
                continue
            if any(r in targets or r in dependents
                   for r in requires_of(comp)):
                dependents.add(comp)
                changed = True
    autostart_hit = autostart and bool(
        targets & {"httpd", "networking"})
    if dependents and not force:
        raise EditionError(
            f"cannot remove {', '.join(sorted(targets))}: "
            f"required by {', '.join(sorted(dependents))} "
            f"(remove those first, or pass --force)")
    if autostart_hit and not force:
        raise EditionError(
            "cannot remove httpd/networking while "
            "httpd_autostart=true (pass --force to also "
            "disable autostart)")
    remove_set = targets | dependents
    for comp in sorted(dependents):
        print(f"warning: also removing {comp} "
              f"(depends on a removed component)")
    if autostart_hit:
        print("warning: httpd_autostart set to false")
        autostart = False
    modules = [m for m in modules if m not in remove_set]
    packages = [p for p in packages if p not in remove_set]
    save_decl(path, ed["name"], ed["description"], modules,
              packages, autostart, "edited in place")
    print(f"removed {', '.join(sorted(remove_set))}")
    print(f"saved {path}: {len(modules)} kernel modules, "
          f"{len(packages)} packages")
    return 0


def cmd_show(argv):
    if len(argv) != 3:
        print("usage: edition.py show <decl.toml>",
              file=sys.stderr)
        return 2
    ed = load(argv[2])
    print(f"edition: {ed['name']}")
    print(f"description: {ed['description']}")
    print("kernel modules: " + " ".join(ed["modules"]))
    print("packages: " + " ".join(ed["packages"]))
    print(f"httpd_autostart: {str(ed['httpd_autostart']).lower()}")
    return 0


def cmd_templates(argv):
    for t in TEMPLATES:
        path = os.path.join(ROOT, "editions", f"{t}.toml")
        try:
            ed = load(path)
            print(f"{t}: {ed['description']} "
                  f"({len(ed['modules'])} modules, "
                  f"{len(ed['packages'])} packages)")
        except EditionError as e:
            print(f"{t}: INVALID ({e})")
    return 0

def main(argv):
    if len(argv) < 2 or (len(argv) < 3 and argv[1] != "templates"):
        print(__doc__, file=sys.stderr)
        return 2
    cmd = argv[1]
    decl_path = argv[2] if len(argv) > 2 else ""
    try:
        if cmd == "new":
            return cmd_new(argv)
        if cmd == "add":
            return cmd_add(argv)
        if cmd == "remove":
            return cmd_remove(argv)
        if cmd == "show":
            return cmd_show(argv)
        if cmd == "templates":
            return cmd_templates(argv)
        ed = load(decl_path)
        if cmd == "validate":
            print(f"edition '{ed['name']}' OK: "
                  f"{len(ed['modules'])} kernel modules, "
                  f"{len(ed['packages'])} packages, "
                  f"{len(ed['kernel_packages'])} kernel packages")
        elif cmd == "emit-shell":
            print(f"EDITION_NAME='{ed['name']}'")
            print(f"EDITION_MODULES='{' '.join(ed['modules'])}'")
            print(f"EDITION_PACKAGES='{' '.join(ed['packages'])}'")
            print(f"EDITION_PACKAGE_DIRS='{' '.join(ed['package_dirs'])}'")
            print("EDITION_KERNEL_PACKAGES="
                  f"'{' '.join(ed['kernel_packages'])}'")
            print(f"EDITION_PLANNED='{' '.join(ed['planned'])}'")
            print(f"EDITION_HTTPD_AUTOSTART='{str(ed['httpd_autostart']).lower()}'")
            print(f"EDITION_NET='{str(ed['net']).lower()}'")
        elif cmd == "generate-kernel":
            if len(argv) != 4:
                print("usage: edition.py generate-kernel <decl> <out>",
                      file=sys.stderr)
                return 2
            generate_kernel(ed, argv[3])
            print(f"generated {argv[3]} for edition '{ed['name']}' "
                  f"from {len(KERNEL_FRAGMENTS)} package fragments "
                  f"(net={str(ed['net']).lower()}, "
                  f"httpd_autostart={str(ed['httpd_autostart']).lower()})")
        elif cmd == "manifest":
            sys.stdout.write(manifest(ed))
        else:
            print(f"unknown command: {cmd}", file=sys.stderr)
            return 2
    except EditionError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
