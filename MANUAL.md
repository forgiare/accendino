# Accendino manual

## Command line invocation

_Accendino_ accepts the following command line arguments:

* `--prefix=<dir>`: the directory where to install generated items
* `-h|--help`: show an help message
* `-v|--version`: display the version
* `--debug`: show extra debugging message during build
* `--no-packages`: don't do any platform packages checks
* `--build-deps`: don't build artifact just do platform packages checks and installation
* `--targets=<targets>`: a coma separated list of targets to build
* `--build-type=<build type>`: kind of build, can be `release` or `debug`
* `--build-as-debug=<artifacts>`: a coma separated list of artifacts (by name or by a name they provide) to build
  in debug mode whatever the `--build-type` is. Can be given multiple times, the lists are merged
* `--work-dir=<dir>`: the top directory where projects will be stored, current directory by default
* `--resume-from=<target>`: resume the build starting at this target
* `--refreshSources`: force updating git sources to their upstream branch, and rebuild any artifact whose
  source actually changed (along with everything depending on it)
* `--refresh`: force rebuilding the requested targets (the ones passed via `--targets`, or the default
  ones), even if they were already built
* `--project=<name>`: sets a project name (used to store all items of this project in the same tree), "work" by default
* `--options=<path>`: path to an ini file containing build options
* `--targetDistrib=<distrib>`: cross compile for another platform: `mingw32` / `mingw64` (Windows binaries built with
  mingw) or `emscripten` (WebAssembly for the browser or node, see [Building for emscripten](#building-for-emscripten)).
  These also set the target arch and the toolchain
* `--targetArch=<arch>`: the target architecture (`i686`, `x86_64`, `arm64` or `wasm32`), the local one by default.
  `aarch64` is accepted for `arm64`, see [Building for the other macOS architecture](#building-for-the-other-macos-architecture)
* `--toolchain=<name>`: the toolchain to use: `default` (autodetected), `gcc`, `clang`, `vs`, `vs/<flavor>`, `mingw`
  or `emscripten`
* `--buildToolsPrefix=<path>`: when cross compiling, where the tools built for the build machine are installed
  (`deploy-build` in the project directory by default), see [Tools for the build machine](#tools-for-the-build-machine)
* `--buildToolchain=<name>`: when cross compiling, the toolchain that builds tools for the build machine (`default`)
* `--ccache`: compile through [ccache](https://ccache.dev), see [Caching in CI](#caching-in-ci)
* `--pruneTools`: at the end of the build, remove from the tools directory what this run didn't use, see
  [Caching in CI](#caching-in-ci)
* `--cachePackage=<dir>`: keep the installed platform packages in `<dir>` and install them from there, see
  [Platform packages](#platform-packages)
* `<accendino file>`: the name of the root _Accendino_ file to load

_Accendino_ uses the `ACCENDINO_PATH` env variable that contains a PATH like list of directories where to search for
accendino source files, separated like `PATH` on the platform: `;` on Windows (`C:\recipes;D:\more-recipes`), `:`
elsewhere.

## Accendino workflow

Here's the steps performed by _Accendino_ when building:

1. the command line is parsed and the build options file is read, the `[accendino]` section of the options file
    can give command line arguments
2. we determine the platform on which we're running, that gives us which package manager is in use on this platform,
    and the target machine: the local one, or the one of `--targetDistrib` / `--targetArch` when cross compiling
3. we determine the toolchain to use for the target
4. the _Accendino_ source files are read, possibly reading the included files
5. the targets to build are determined either by what's provided on the command line or with `DEFAULT_TARGETS` given
    in the _Accendino_ source file
6. tool dependencies are resolved: without cross compilation `toolDeps` are merged into `deps`. When cross compiling
    and some artifacts have `toolDeps` (or a `native:` target is requested), a toolchain is chosen for the build
    machine (`--buildToolchain`) and the _Accendino_ source files are read a second time for the build machine,
    that adds `native:<name>` artifacts installed in `--buildToolsPrefix`, see
    [Tools for the build machine](#tools-for-the-build-machine)
7. _Accendino_ creates a build plan, that's a sequence of artifacts to build where each artifact comes after its
    dependencies, `native:` artifacts included
8. given the build plan _Accendino_ checks which platform packages are needed (for the target and for the build
    machine) and try to install the ones which are missing
9. the toolchains are activated, the target one and the one of the build machine if any
10. then it's the build step: for each artifact of the build plan, _Accendino_ will
    * checkout the source code of the build artifact
    * run commands to prepare the source directory
    * run commands to prepare the build directory, unless the commands and the environment are the same as the
      ones of the previous run (they're saved in `accendino.prepared` in the build directory) and none of its
      dependencies was rebuilt since. Environment variables that change from one session to another without any
      impact on the build are ignored in this comparison (`SSH_CONNECTION`, `PWD`, `SHLVL`, the `<id>_POSIX_FD_STATE`
      of Win32-OpenSSH, the `PSExecutionPolicyPreference` set by `powershell -ExecutionPolicy`, ...), so a new SSH
      connection or another shell doesn't rebuild everything. When the build of an artifact failed, its dependencies
      are compared with its last prepare: fixing and rebuilding a dependency prepares it again
    * build and install, unless the artifact was already built (`accendino.built` in the build directory) and none
      of its dependencies was rebuilt since

Meson artifacts restart from an empty build directory when their environment or their options changed since the last
prepare, or when the last configure failed: `meson --reconfigure` keeps the programs found by the first configure
(compilers, pkg-config, ...) and ignores the environment selecting other ones. Other builders reuse their build
directory.

If a `--resume-from` argument is given we start the build plan from the provided build artifact. `--refresh` forces
the rebuild of the requested targets, and `--refreshSources` the rebuild of the artifacts whose git sources changed;
in both cases the artifacts depending on them are rebuilt too.

## Build options files
A build options file is an ini file containing options for the build, the `accendino` section of the file is
injected to the command line argument parser of _Accendino_, that means that options that you may provide on the command
line can also be passed via this build options file. So for instance:

```ini
[accendino]
prefix=/opt/install-there
build-type=debug

....

```

Otherwise the conventions in _Accendino_ files are:

* to have a section per built item and provide options there
* the `fromSources` options forces this artifact to be built from sources instead of using platform packages

For instance with this file:
```ini
[libusb]
fromSources=on

[ffmpeg]
fromSources=on
with_x264=on
```

`libusb` and `ffmpeg` will be built from sources. And we require to have the support of `x264` in ffmpeg.

When cross compiling, the [artifacts for the build machine](#tools-for-the-build-machine) first look for an option in a
`native:<section>` section, then in `<section>`. With this file, `libusb` is built from sources for the build
machine only:
```ini
[native:libusb]
fromSources=on
```


## Custom source file
_Accendino_ is there to pull your sources and build a your software with complex dependencies, to achieve this you
ship a _source_ file that is a python script listing new dependencies and packages to build. The [forgiare](https://github.com/forgiare/accendino/blob/master/forgiare.conf)
file give an example of such capacity, it will substitute the official _ogon_ repo with last changes from the _forgiare_ project.

_Accendino_ reads a source file and interprets it as a python file and when done it will search for these variables:

* `DEFAULT_TARGETS : str` : contains the default build artifacts to build when no target is given on the command line (coma separated string)
* `ARTIFACTS : List[Any]` : contains a list of build artifacts
* `PROJECT : str` : an optional project name, it allows to store all the build items (sources and binaries) in a specific directory. Like the `--project` command line argument
* `CROSS_PLATFORM_FILE_CHOOSER : Callable` : an optional function with the signature `(builder: str, machine: Machine) -> str`
     that returns the path of the cross compilation file for the given `builder` (`cmake` or `meson` for now) when cross
     compiling for `machine` (it has `distribId`, `targetDistrib`, `arch`, `toolchainObj`, ...). When it's not defined or
     returns `None`, the cross file of the toolchain is used: the `mingw` toolchain has cross files for Debian/Ubuntu
     (shipped with _Accendino_) and Fedora/Redhat (the ones of the distribution), the `emscripten` toolchain has its own and
     the `clang` toolchain (the default on macOS) has the ones to build for the other macOS architecture.
     A cross compilation without cross file stops before building

When interpreting the source file _Accendino_ provides some useful variables and functions to the source file:

### Variables

* `accendinoVersion : str`: the version of _Accendino_
* `buildType : str`: the kind of build usually contains `debug` or `release`
* `distribId : str`: the local distribution id can be `Debian`, `Ubuntu`, `redhat`, `Fedora`, `Windows`, `Darwin` (for MacOsX)
* `distribVersion : str`: the version associated with the distribution in `distribId`
* `targetArch : str`: the destination architecture `x86_64`, `i686`, `arm64` (also on Linux where the
  system calls it `aarch64`), `wasm32`
* `targetDistribId : str`: the destination target id can be `Debian`, `Ubuntu`, `redhat`, `Fedora`, `Windows`, `Darwin`, `mingw` or `emscripten`
* `toolchain : str`: name of the toolchain
* `crossCompilation : bool`: tells if the build is any kind of cross compilation
* `libdir : str`: the library directory to use for this distribution (typically `lib` or `lib64`)
* `buildingTools : bool`: `True` when the files are evaluated for the build machine, to build tools used when cross
  compiling (see [Tools for the build machine](#tools-for-the-build-machine))
* `toolsForDistribId : str`, `toolsForArch : str`: when `buildingTools` is `True`, the target the tools are built for
  (`mingw` and `x86_64` for instance), `None` otherwise
* `UBUNTU_LIKE  : str`: contains `Debian|Ubuntu` a shortcut for dpkg based distributions
* `REDHAT_LIKE : str`: contains `Fedora|Redhat` a shortcut for rpm based distributions

### Platform version condition

_Accendino_ implements some version comparison conditions with the format `<operator> <distribId> <version>`, we
have these operators available:

* `=` or `==`: true if exact match, `version` is optional for this operator
* `!` or `!=`: true if different from, `version` is optional for this operator
* `<`, `<=`, `>` or `>=`: version comparison operators

Some examples:

* `= Fedora`: match if we're running on Fedora
* `== Ubuntu 18.04`: match if we're running on Ubuntu 18.04
* `>= Debian 12.00`: match if we're running on Debian 12.0 and later

### Functions

* `stdGitSourceFromOptions(key: str, url: str, tag: str = 'master') -> Source`: creates a `GitSource` by looking at options ini file in the `key`
    section for `url` and `tag` keys, and otherwise use the provided ones in `url` and `tag`. That allows to give a default location for the Git source
    that can be overriden by the option ini file. For instance with this option file:
    ```
    [toto]
    url=https://mygit.selfhosted.com/toto.git
    tag=specialTag
    ```
    and `stdGitSourceFromOptions('toto', 'https://git.toto.org/toto/git', 'master')`, you'll get a git source from your repo and on your tag;
* `stdBuildFromSourceTest(key: str, lokals, default_option: bool) -> bool`: returns if an artifact should built from sources. For that this function
    first look in the local variables provided in `lokals` and look for `key + '_forceBuild'` and see if it's true. That allows an accendino file to set a 
    `wayland_forceBuild` variable that will be caught in `wayland.accendino` to force a build from sources. The function then look at a `fromSources` key in the
    option ini file in the section `key`;
* `checkAccendinoVersion(cond: str) -> bool`: checks if you're running on a given _Accendino_ version. The condition is something like `<op> <version>` with `op`
    than can be `=`, `==`, `!`, `!=`, `<`, `<=`, `>` or `>=`. And `version` is the version string with 3 digits. For example: `cond='>= 0.5.1'`;
* `checkDistrib(cond : str) -> bool`: checks if the current distribution matches the [platform version condition](#platform-version-condition)
    given in `cond`;
* `getOption(opt: str, defaultValue) -> bool|str`: look for a build option in the build option file. The format for `opt` is `<section>.<variable>` so for instance
  `ffmpeg.fromSources` will look in the `ffmpeg` section of the INI file and will look for the `fromSources` variable. If the variable or the section are missing the
  default value is returned;
* `include(name : str, include_once: bool = True) -> bool`: allows to include another _Accendino_ source file. _Accendino_ will search for this file in the following
    locations: `.`, `pocket`, paths given in the `ACCENDINO_PATH` env variable, and finally in the pockets directory of _Accendino_. If `include_once` is set to `True`
    the file is just included once;
* `pickDeps(name : str) -> List[str]`: returns a copy of the artifact dependencies of the build artifact named `name`.
    This is useful if you define a build artifact that is just the variant of another one;
* `pickPkgDeps(name : str, extra = None, override : bool = False) -> Dict[str, List[str]]`: returns a copy
    of the package dependencies of the `name` build artifact. `extra` packages definitions are added to the result.
    `override` is true, the extra entries overrides the existing values instead of being added .For instance with
    `source deps={'Fedora': ['pack1'], 'Ubuntu': ['pack2'] }` and `extra={'Ubuntu': ['pack3']}` with `override=True`
    you have `{'Fedora': ['pack1'], 'Ubuntu': ['pack3'] }`).
    With `override=False`(the default) you have `{'Fedora': ['pack1'], 'Ubuntu': ['pack2', 'pack3'] }`). This is useful if you define a build
    artifact that is just the variant of another one;
* `mergePkgDeps(d1 : Dict[str, List[str]], d2 : Dict[str, List[str]]) -> Dict[str, List[str]]`: merges two [platform packages dependencies](#platform-packages-dependencies)
    dictionaries together, concatenating the package lists of keys present in both. For instance with `d1={'Ubuntu': ['pack1']}` and `d2={'Ubuntu': ['pack2'], 'Fedora': ['pack3']}`
    you get `{'Ubuntu': ['pack1', 'pack2'], 'Fedora': ['pack3']}`;
* `abort(msg: str = None) -> None`: immediately stops the whole _Accendino_ run with exit code `1` showing the optional error message;
* `findAsset(item: str, asset: str) -> str`: returns the absolute path of the `<item>/<asset>` file, searched like included accendino files,
    or `None` if not found. The extra files needed by an accendino file are stored in a directory with the same name, for instance
    `findAsset('cef', 'cef-install.cmake')` in `cef.accendino`;

### Objects

* `DepsAdjuster(cond : str, add : List[str], drop : List[str])`: an object that can adjust the dependency list based on the platform. `cond` contains a
    [platform version condition](#platform-version-condition) string to test, if that condition is met then we add the items in the `add` list, and we remove
    items from the `drop` list.
    For example, `DepsAdjuster('< Debian 11.00', add=['pkg1'])` will add `pkg1` as dependency if we're building under a Debian with a version before `11.00`. `DepsAdjuster` can be
    used for build artifacts dependencies or for platform packages. The common cases are: on all Ubuntu version you need the same platform packages except that the package is renamed starting at
    a given version. Another common case is build artifact dependencies, where a platform lib is not available after a given Ubuntu version and you need to build it by hand and so add a build artifact
    dependency;
* `logging`: an export of the `zenlog` module. You can use it to log your messages with for instance `logging.debug('hello from the accendino file')`;
* `NativePath(*args, **kwargs)`: an object representing a native path (with `\` under windows or `/` under posix). `args` are the path components of the path
    If needed you can ship `prefix=<prefix>` or `suffix=<suffix>`, these strings are added before or after the generated path. For instance
    `NativePath('{srcdir}', 'toto', 'bin', prefix='--mypath=', suffix='-after')` will generate `--mypath={srcdir}/toto/bin-after` under posix or
    `--mypath={srcdir}\toto\bin-after` under windows. This is very usefull if you need to pass a path to a tool that must be in native path notation.
* `RunInShell(args: T.list)`: notify that the given command shall always be run on a real shell so either the regular shell under unix, or the msys2   
    shell under windows;


### Sources

`Source` objects are invoked to checkout your code, we have these available:

* `GitSource(url: str, branch: str, depth: int = 1, shallow_submodules: bool = True, recurse_submodules: bool = False)` : a source that checks out the code from `git`.
    Parameters mimick the `git` command line arguments;
* `LocalSource(srcdir : str, do_symlink : bool = False)` : a source that uses code stored in a local directory. If `do_symlink` is true, the code is just symlinked
    in the _Accendino_ sources directory, otherwise the whole source tree is copied. When `srcdir` changes (in the build options file for instance), the
    symlink is replaced to point to the new directory and the artifact is rebuilt. Changes made in the linked tree are not detected, use `--refresh` to
    rebuild after editing it;
* `RemoteArchiveSource(url: str, saveAs: str = None, compression_method: str = 'guess', strip_depth: int = 0, checked_file: str = 'aclocal.m4)`: sources
    contained in a remote archive. The archive will be downloaded and then decompressed. `strip_depth` allows to strip the version directory if any (like if the archive expands
    to `libressl-1.4.2/...`), it works for tar and zip archives;

### Platform packages dependencies
Platform packages dependencies are expressed as a `dict` with the key that is the target distribution. It takes in account
cross compilation with the `<distrib>-><targetDistrib>@<arch>` format. We also support the `|` syntax to match multiple distributions at once.

The corresponding list value is packages that are needed (we check that they are installed and install them if missing) to build.
The list can also contain `DepsAdjuster` objects, this way you can specify generic needed package and

Here's some examples for the key:
* `Fedora` matches any Fedora version
* `Fedora|Redhat` matches when building on Fedora or Redhat
* `Debian 12` matches Debian version 12
* `Ubuntu 24.04` matches Ubuntu 24.04
* `Darwin` matches builds on MacOs
* `Windows` matches builds on Windows
* `Fedora->mingw@x86_64` matches build on a Fedora for a cross build to mingw64
* `Ubuntu->emscripten@wasm32` matches build on a Ubuntu for a cross build to emscripten

Here's some full examples:
* `'Ubuntu|Debian': ['libprotobuf-c-dev', DepsAdjuster('>= Ubuntu 22.04|>= Debian 12.00', add=['thrift-compiler', 'libthrift-dev'])]` always require the `libprotobuf-c-dev` when
    under Ubuntu or Debian. If we're on a Ubuntu greater or equal to 22.04 or a Debian greater or equal to 12, then also require `thrift-compiler` and `libthrift-dev`;
* `'Fedora->mingw@x86_64': ['mingw64-zlib']` when cross compiling on Fedora to mingw64, require the mingw64-zlib rpm package;

The Windows platform has a special format for package names that is `<packageType>/<packageName>`. packageType can be:
* `choco`: search for packages handles with Chocolatey
* `path`: search for the given executable in the PATH

So for instance :
* `choco/nasm` means "check and install the `nasm` package of Chocolatey"
* `path/nasm` means "checks for `nasm.exe` in the PATH"

You can also use alternative installations using the `|` separator and give this way the search order. So for instance `choco/nasm|path/nasm.exe` means
"check that the nasm package of chocolatey, and then nasm.exe in the PATH, and if not found then install nasm from chocolatey"

For native Windows builds `PKG_CONFIG_LIBDIR` and `PKG_CONFIG_PATH` are `;` separated (the paths contain `C:`), and
`MesonBuildArtifact` requires `choco/pkgconfiglite|path/pkg-config.exe`: meson refuses the `pkg-config` of Strawberry
Perl, that is often found first in the PATH, so `PKG_CONFIG` is set to the `pkg-config.exe` found.



### Build artifacts

All build artifacts share the same parameters:

* `name : str`: name of this artifact;
* `deps : List[str]`: a list of the name of build artifacts that this artifact depends on for the build;
* `srcObj : accendino.sources.Source`: a [`accendino.sources.Source`](#sources) object that will checkout your sources;
* `provides : List[str] | str`: a list of build artifacts that this artifact provides. For instance you can have a `freerdp2` artifact that provides `freerdp`;
* `pkgs : Dict[str, List[str]]`: a dictionary of platform packages dependencies, see the [previous paragraph](#platform-packages-dependencies) for the syntax of this dictionary;
* `toolchainArtifacts = 'c'`: a list or a coma separated string of toolchain artificats that you are needed by this build item. Usual values argument
 `c` or `c++`, it will be used to add package requirements;
* `toolDeps : List[str]`: build artifacts that this artifact uses as tools during its build (a code generator for
  instance). Without cross compilation they are plain dependencies, when cross compiling they are built for the build
  machine (see [Tools for the build machine](#tools-for-the-build-machine)).
* `buildMachineOnly = False`: the artifact only makes sense as a tool for the build machine (a code generator,
  an assembler...). When cross compiling it is not built for the target, and dependencies to it from target artifacts
  are tool dependencies (see [Tools for the build machine](#tools-for-the-build-machine)).


When giving commands, you can use these format string they will be replaced by their respective values:

* `prefix`: the `--prefix` argument given to _Accendino_ in native form (with `/` under posix and `\` under windows)
* `prefix_posix`: the `--prefix` argument given to _Accendino_ in posix form (with `/` in the path)
* `prefix_msys2`: the `--prefix` argument given to _Accendino_ as a msys2 path form (so `c:\\toto` will become `/c/toto`)
* `libdir`: where libraries are usually built and installed (`lib` on most places, `lib64` on redhat like systems)
* `srcdir`: the source directory of this artifact in native form (with `/` under posix and `\` under windows).
    Useful to run commands in the source tree (for projects that needs `autogen.sh` / `bootstrap`)
* `srcdir_posix`: the source directory of this artifact in posix form (with `/` in the path)
* `builddir`: the build directory of this artifact in native form (with `/` under posix and `\` under windows)
* `builddir_posix`: the build directory of this artifact in posix form (with `/` in the path)
* `build_prefix`, `build_prefix_posix`: where tools for the build machine are installed (`--buildToolsPrefix`) when cross
  compiling, the same as `prefix` otherwise

Specific build artifacts objects and their signatures:

* `DepsBuildArtifact(name: str, deps=[], provides=[], pkgs={})`: a meta build artifact that can used to group other build artifacts
* `BuildArtifact(name: str, deps, srcObj, extraEnv={}, provides=[], pkgs={}, prepare_cmds = [], build_cmds=[])`: a generic build artifact with prepare commands and build commands
* `CMakeBuildArtifact(name: str, deps, srcObj, cmakeOpts=[], parallelJobs=True, extraEnv={}, provides=[], pkgs={}, cmakeProjectDir='{srcdir}')`: a build artifact that uses `cmake` to be built.
    `cmakeProjectDir` is the directory of the `CMakeLists.txt` to use, by default the root of the sources. It can point to an asset (see `findAsset()`) to install a prebuilt
    distribution that doesn't have a CMake project, the sources directory is then available as `{srcdir}` in `cmakeOpts`
* `QMakeBuildArtifact(name: str, deps, srcObj, extraEnv={}, provides=[], pkgs={})`: a build artifact relying on `qmake` / `make` to build
* `AutogenBuildArtifact(name: str, deps, srcObj, autogenArgs=[], noconfigure=False, isAutogen=True, configureArgs=[], runInstallDir=None, extraEnv={}, provides=[], pkgs={}`:
    a build artifact that relies on `autotools` / `make` to build
* `MesonBuildArtifact(name: str, deps, srcObj, mesonOpts=[], parallelJobs=True, extraEnv={}, provides=[], pkgs={})`: a build artifact that relies on `meson` to build
* `CustomCommandBuildArtifact(name: str, deps, srcObj, extraEnv={}, provides=[], pkgs={}, prepare_src_cmds=[], prepare_cmds=[], build_target='all', install_target='install', builder='make')`: build artifact with the provided `builder` (can be `make`, `makeMsys2`, `nmake` or `ninja`) with specified commands to prepare the source and build directory
* `CargoBuildArtifact(name: str, deps, srcObj, cargoOpts=[], features=[], noDefaultFeatures=False, capi=False, locked=False, parallelJobs=True, extraEnv={}, provides=[], pkgs={}, cargoProjectDir='{srcdir}', rustVersion='system')`:
    a rust crate built with `cargo`. By default its binaries are installed in `{prefix}/bin` with `cargo install`, with `capi=True`
    the crate is a library with a C API built and installed (libraries, headers and pkg-config files) with [cargo-c](https://github.com/lu-zero/cargo-c).
    `cargoProjectDir` is the directory of the `Cargo.toml` (a workspace member for instance), `features` and `noDefaultFeatures`
    select the cargo features, `locked` builds with the versions of `Cargo.lock` and `cargoOpts` are extra arguments for `cargo install` / `cargo cinstall`.
    With `rustVersion='system'` rust comes from the platform packages, otherwise it is a rustup toolchain (`stable`, `1.85.0`, ...)
    installed with rustup in the tools directory (`tools/rust`). When cross compiling the crate is built for the rust target of the
    target machine (`x86_64-pc-windows-gnu`, `wasm32-unknown-emscripten`, ...), added to the rustup toolchain when needed.
    The full signature has also `mode=None, packages=[], installs={}, extraInstalls=[], cargoRunDir='{builddir}'`:
    * `mode` is `'install'` (the default, `cargo install` as described above), `'capi'` (the same as `capi=True`) or `'workspace'`;
    * with `mode='workspace'` the packages of a cargo workspace are built with one `cargo build` (they share their dependencies),
      `packages` are the packages to build (`-p`), the default members of the workspace when empty. The binaries of these packages
      are then installed in `{prefix}/bin` and their `cdylib` libraries in `{prefix}/{libdir}` (on Windows the DLLs in
      `{prefix}/bin` and their import libraries in `{prefix}/{libdir}`). `installs` gives another destination directory for some of
      them: the key is the binary name, or the library target or package name, the value the directory (or `None` to not install it).
      `extraInstalls` are other files to install as `(file, destinationDirectory)` tuples, the files can use `{cargo_outdir}`, the
      directory where cargo puts what it builds (for files generated by build scripts);
    * `cargoRunDir` is the directory where cargo runs, with `'{srcdir}'` the `.cargo/config.toml` of the sources is used (cargo may
      then update the `Cargo.lock` of the sources);
    * the values of `extraEnv` can use the format strings above (`{prefix}`, `{libdir}`, ...).

    ```python
    CargoBuildArtifact('myproject', [], LocalSource('../myproject', True), mode='workspace',
        packages=['myproject-server', 'myproject-plugin'],
        installs={'myproject-helper': '{prefix}/lib/myproject', 'myproject_plugin': '{prefix}/lib/myproject/plugins'},
        extraInstalls=[('{srcdir}/include/myproject.h', '{prefix}/include')],
        extraEnv={'MYPROJECT_PREFIX': '{prefix}'})
    ```
* `QtInstaller(name: str, deps=[], flavor=6, version='latest', modules=[], provides=[], pkgs={}, aqtArch=None, aqtVersion='3.3.0')`:
    Qt, see [Qt](#qt)
* `PackageArtifact(name: str, deps, packageName=None, version=None, maintainer=None, description=None, ...)`: a binary
    package of the files installed by other artifacts, see [Binary packages](#binary-packages)

### Customizing build artifacts

An accendino file can subclass a build artifact class to adjust what it does. These methods are meant to be overridden:

* `exportedEnv(self, config) -> Dict[str, str]`: environment variables given to the artifacts depending on this one
  (directly or not). The values of PATH like variables (`PATH`, `CMAKE_PREFIX_PATH`, `PKG_CONFIG_LIBDIR`, ...) are
  prepended to the existing ones. That's how an aqt installed Qt is found by its users;
* `beforePrepare(self, config, settingsChanged: bool) -> None`: called when the prepare commands are about to run,
  `settingsChanged` is `True` when the environment or the commands differ from the ones of the last prepare. That's
  where `MesonBuildArtifact` cleans its build directory;
* the methods filling `prepare_cmds` and `build_cmds`, for instance `setMakeNinjaCommands()` for
  `CustomCommandBuildArtifact`. Commands are `(args, workingDir, description)` tuples, using the
  [format strings](#build-artifacts) above.

The accendino file is executed with its own namespace: the methods of a class defined there don't see the names it
defines or that _Accendino_ injects (`logging`, the artifact classes, `getOption()`, ...). Use `super()` to call the
parent class, `self` for the artifact settings, and import the modules you need in the method. For instance
`openssl.accendino` installs the pkg-config files that `nmake install_sw` doesn't:

```python
class OpensslMsvcBuildArtifact(CustomCommandBuildArtifact):
    def setMakeNinjaCommands(self, config, *args, **kwargs):
        super().setMakeNinjaCommands(config, *args, **kwargs)
        pcDir = '{prefix}/{libdir}/pkgconfig'
        self.build_cmds += [
            (['cmake', '-E', 'make_directory', pcDir], '{builddir}', 'creating the pkg-config directory'),
            (['cmake', '-E', 'copy', 'exporters/libcrypto.pc', 'exporters/libssl.pc', 'exporters/openssl.pc', pcDir],
             '{builddir}', 'installing the pkg-config files'),
        ]
```

### Qt

`QtInstaller()` returns an artifact named `name` that gives Qt 5 or 6 (`flavor`) to the artifacts depending on it:

```python
QtInstaller('qt6', flavor=6, version='latest', modules=['qtwebsockets', 'qtmultimedia'])
```

* `modules` are named like Qt repositories (`qtwebsockets`, `qtmultimedia`, `qt5compat`...), `qtbase` is always
  there; `qtbase-private` asks for the private headers of qtbase with platform packages;
* with `version='system'` it's a `DepsBuildArtifact` requiring the platform packages of these modules (Debian/Ubuntu,
  Fedora/Redhat, Arch and Homebrew names), `pkgs` adds other ones;
* otherwise Qt is installed with [aqtinstall](https://github.com/miurahr/aqtinstall) (`aqtVersion`, in a venv of the
  tools directory) in the `qt/<host>-<target>-<arch>` directory of the tools directory. `version` is `latest` (the
  latest `<flavor>` release), `<major>.<minor>` (its latest release) or a precise version (`6.8.3`). `latest` and
  `<major>.<minor>` are resolved once and kept until `--refreshSources`, changing the version or the modules
  reinstalls Qt and rebuilds what depends on it. With aqt, `qtdeclarative`, `qtsvg`, `qttools`, `qttranslations`
  and `qtwayland` come with the base installation. The aqt architecture is chosen for the target and the toolchain
  (`linux_gcc_64`, `win64_msvc2022_64`, `win64_mingw` when cross compiling with mingw, `clang_64` for macOS, ...) or
  given with `aqtArch`.

The artifacts depending (directly or not) on an aqt installed Qt get its directory in `CMAKE_PREFIX_PATH` and
`PKG_CONFIG_LIBDIR`, and its `bin` directory in `PATH`. When cross compiling, Qt 6 also needs its tools for the build
machine: the target artifact has itself as tool dependency, the `native:<name>` installation is given in `QT_HOST_PATH` (read
by Qt's CMake files) and its `bin` directory in `PATH`. aqt doesn't provide Qt for emscripten nor for Linux cross
compilation.

Programs installed in the prefix don't have an RPATH to the aqt Qt: run them with `LD_LIBRARY_PATH` (Linux), or use
Qt's deployment tools.


## Binary packages

`PackageArtifact` makes a binary package of the files installed by other artifacts: a `.deb` for Debian and Ubuntu,
a `.rpm` for Fedora and Redhat (and its clones). It is built on the target distribution, without cross compilation,
`packageFormat` is `auto` (from the distribution), `deb` or `rpm`:

```python
ARTIFACTS += [
    PackageArtifact('ogon-deb', ['ogon'], includeDeps=True,
        packageName='ogon', version='1.0.0', revision='1',
        maintainer='Me <me@example.com>', packageLicense='Apache-2.0',
        description='the ogon RDP server\nThe RDP server and its libraries.',
        depends={'Ubuntu|Debian': ['xkb-data'], 'Fedora|Redhat': ['xkeyboard-config']},
        scripts={'postinst': 'systemctl daemon-reload || true\n'}),
]
```

```console
accendino --prefix=/opt/ogon --targets=ogon-deb ogon.accendino
```

The artifacts are built as usual, then installed again in a staging directory, like with `DESTDIR`: the files of
`{prefix}/bin` go in `<staging>/{prefix}/bin`. So `--prefix` must be where the package installs them, `/opt/<project>`
avoids conflicts with the packages of the distribution (that you may have rebuilt from sources), but then the
programs need an RPATH to find the libraries of the prefix (`CMAKE_INSTALL_RPATH`, meson's `install_rpath`, ...) or an
`ld.so.conf.d` file.

* `deps` are the artifacts to package, with `includeDeps=True` the artifacts they depend on (recursively) are packaged
  too. Artifacts that come from platform packages (that are only dependencies) are skipped, so with the
  `fromSources` options you choose what's built and packaged, and what the package depends on;
* `files` packages only some of the installed files, `excludeFiles` leaves some out: globs over the installed paths
  (`*` also matches `/`) or directories (what's below them), with the format strings (`{prefix}/bin/app-*`,
  `{prefix}/include`). So an artifact can make several packages, see below. A pattern of `files` that matches
  nothing is a warning, a package without any file an error;
* the dependencies of the package are computed from its programs and libraries, by `dpkg-shlibdeps` or `rpmbuild`.
  `depends` adds other ones, as [platform packages dependencies](#platform-packages-dependencies) (the entry with
  the distribution version wins over the one without). `{version}` in them is the version of the package, for the
  packages made together (`ogon (= {version})`, `ogon = {version}` for rpm). A library found in the prefix but not
  packaged makes `dpkg-shlibdeps` fail: package the artifact that installs it (`includeDeps`); for a rpm it's a
  warning, about the requirements that no installed package provides;
* the version of a `.deb` is `<version>-<revision>~<distrib><distribVersion>` (`1.0.0-1~ubuntu24.04`), so that
  packages for several distributions can go in the same repository. A `.rpm` has the version `<version>` and the
  release `<revision>.<dist>` (`1.0.0-1.fc45`, `1.0.0-1.el9`), an epoch is given in the version (`2:1.0.0`).
  `distribSuffix=False` removes the suffix, a string replaces it (`distribSuffix='bookworm'`);
* `controlFields` gives other fields of the control file (`Conflicts`, `Provides`, `Homepage`...), `section` and
  `priority` its fields (`misc` and `optional`). For a rpm `rpmFields` gives other tags of the spec file (`URL`,
  `Conflicts`, `Provides`...), the `Homepage` of `controlFields` is its `URL` by default, and `packageLicense` the
  `License` (a SPDX expression, `LicenseRef-Unspecified` with a warning when it's missing);
* `scripts` are the maintainer scripts (`preinst`, `postinst`, `prerm`, `postrm`), started with `#!/bin/sh` and
  `set -e` if they don't have a `#!` line. A rpm has the scriptlets `pre`, `post`, `preun`, `postun`, `pretrans` and
  `posttrans`, the Debian scripts are used for the missing ones (`postinst` for `post`...), mind that their
  arguments differ (rpm gives the number of installed instances of the package);
* the files in `/etc` and `{prefix}/etc` are configuration files (dpkg keeps them when they were modified, rpm
  installs them with `%config(noreplace)`), a `.deb` gets an `ldconfig` trigger when it has libraries and the prefix
  is `/usr` or `/usr/local` (the file triggers of glibc do it for rpm);
* the programs and libraries of a release build are stripped (`strip=False` keeps their symbols), the files are
  owned by root and not writable by the group and the others;
* the package is written in the `dist` directory of the project (`outputDir` to change it, it can use the format
  strings), as `<packageName>_<version>_<arch>.deb` or `<packageName>-<version>-<release>.<arch>.rpm`. It is built
  again when one of the packaged artifacts is rebuilt or when the settings of the package change.

A rpm is made with `rpmbuild` from a generated spec file (in the `rpm` directory of the build directory of the
artifact), whose `%install` copies the staged files: no debuginfo package, the post-processing of rpm (stripping,
compressing man pages, changing shebangs...) is disabled. The package owns its directories, except the ones owned by
packages of the build machine (`/opt`, `/usr/bin`...).

Several packages from the same artifacts, the development files apart:

```python
ogon_devFiles = ['{prefix}/include', '{prefix}/{libdir}/pkgconfig']
ARTIFACTS += [
    PackageArtifact('ogon-deb', ['ogon'], packageName='ogon', excludeFiles=ogon_devFiles, ...),
    PackageArtifact('ogon-dev-deb', ['ogon'], packageName='ogon-dev', files=ogon_devFiles,
        depends={'Ubuntu|Debian': ['ogon (= {version})']}, ...),
]
```

Each package stages the artifacts again, then keeps its files. For a `.deb` a library must be in the package of the
programs linking with it (`dpkg-shlibdeps` only finds the libraries of the package), and two packages must not have
the same file (dpkg and rpm refuse to install the second one).

The staged install runs the install commands of the artifacts with `DESTDIR` set (and `INSTALL_ROOT` for qmake), `make`
also gets them on its command line as some Makefiles set `DESTDIR`. `CargoBuildArtifact` installs with `--root`,
`--destdir` or in the staging directory. An artifact class can change how it's done with
`stagedInstallCmds(config, destdir)` and `stagedInstallEnv(destdir)`.

`tests/packaging/packaging.accendino` packages a cmake library and program, a meson program using the library, and
the data of a Makefile, in a `.deb` or a `.rpm`.

## Tools for the build machine
Some artifacts produce programs that are run during the build of others: `protoc` generates code from `.proto` files,
Qt has `moc` and `rcc`, `wayland-scanner` generates protocol code... When cross compiling these programs must be built
for the machine running the build, while the libraries of the same project are needed for the target. So what makes
something a tool is the dependency, declared with `toolDeps`:

```python
CMakeBuildArtifact('myapp', ['protobuf-artifact'], src,
    toolDeps=['protobuf-artifact'],
    cmakeOpts=['-DProtobuf_PROTOC_EXECUTABLE={build_prefix_posix}/bin/protoc'])
```

Here `myapp` links with the `libprotobuf` of the target and runs the `protoc` of the build machine.

Without cross compilation `toolDeps` are merged into `deps` and nothing else changes. When cross compiling and some
artifacts have `toolDeps` (or a `native:` target is requested), _Accendino_ evaluates the _Accendino_ files a second
time, with a new context describing the build machine:
* `targetDistribId` and `targetArch` are the ones of the local machine and `crossCompilation` is `False`, so recipes
  pick platform packages or native builds as usual;
* `buildingTools` is `True` and `toolsForDistribId` / `toolsForArch` tell the target the tools are for. Recipes use it
  to build less (only the tools), or to keep tools and target libraries at the same version;
  `protobuf.accendino` for instance builds `protoc` from sources when the target `libprotobuf` is built from sources:
  ```python
  protobuf_forDistribId = toolsForDistribId if buildingTools else targetDistribId
  protobuf_fromSources = getOption('protobuf.fromSources', protobuf_forDistribId in ('Windows', 'mingw', 'emscripten',))
  ```
* options are first searched in `native:<section>` sections;
* the artifacts of this evaluation are named `native:<name>` (with their provides and dependencies), are installed in
  `--buildToolsPrefix` and their source and build directories are named `native-<name>`. They can be requested with
  `--targets=native:<name>`.

Tool dependencies of the target artifacts point to these `native:` artifacts. When building target artifacts, the `bin`
directory of the build prefix is added to `PATH` and `CMAKE_PROGRAM_PATH`, and its library directory to
`LD_LIBRARY_PATH` (`DYLD_LIBRARY_PATH` on macOS) so that tools linked with shared libraries can run. The
`tests/cross-tools` directory contains an example cross compiling programs that run `protoc` (built with CMake and
with meson), `protoc-gen-c` (protobuf-c) and `wayland-scanner`.

An artifact created with `buildMachineOnly=True` is never built for the target when cross compiling: it only exists as
`native:<name>`, the dependencies of target artifacts to it become tool dependencies and asking for it in `--targets`
builds its `native:` version. Without cross compilation it's a regular artifact.

Meson knows the difference between the two machines: `dependency(..., native: true)` and `find_program(..., native:
true)` look for things of the build machine. When cross compiling, _Accendino_ gives meson a native file
(`accendino-native.ini` in the build directory) where `pkg-config` searches the build prefix and the system
directories, instead of the target directories of `PKG_CONFIG_LIBDIR`; the build prefix is also in `cmake_prefix_path`
for the build machine. CMake has no such notion, CMake projects find tools with `find_program()` thanks to
`CMAKE_PROGRAM_PATH`.
When a meson artifact is prepared again (because one of its dependencies was rebuilt for instance), _Accendino_ clears
meson's cache of found dependencies first, so that their new versions are seen.

An artifact can use its own tools: `wayland` builds `wayland-scanner` and uses it to generate its protocol code. Its
`toolDeps` contain `wayland-artifact`: without cross compilation a tool dependency on the artifact itself is ignored, when
cross compiling the target `wayland` is built without its scanner and uses the one of `native:wayland`, that only builds
`wayland-scanner`.

## Building for emscripten
With `--targetDistrib=emscripten` _Accendino_ builds WebAssembly with [emscripten](https://emscripten.org), for instance
`accendino --targetDistrib=emscripten --targets=freerdp3 freerdp.accendino` builds FreeRDP's SDL3 client for the browser.

The `emscripten` toolchain uses the emsdk pointed by the `EMSDK` env variable when it is set (like in the
`emscripten/emsdk` docker image). Otherwise it installs emsdk in the `tools/emsdk` directory of the project, it
only needs `git`, `python3`, `xz` and `tar` on the host. The toolchain sets `CC=emcc`, `CXX=em++`, `AR=emar`
and the environment of `emsdk_env.sh` for all the build commands.

Options in the `emscripten` section of the build options file:
* `version`: the emsdk version to install when `EMSDK` is not set (`6.0.11` by default);
* `pthreads`: compile and link everything with `-pthread` (on by default), needed for shared memory and so to use
  threads in the program.

What changes compared to a native build:
* there are no shared libraries in WebAssembly: the cmake cross file sets `BUILD_SHARED_LIBS=OFF` by default and meson
  builds use `-Ddefault_library=static`. Projects with their own option for this (like zlib's `ZLIB_BUILD_SHARED`) must
  be told explicitly;
* the cmake cross file wraps emsdk's `Emscripten.cmake` (what `emcmake` does) and adds the deploy prefix to
  `CMAKE_FIND_ROOT_PATH`, so `find_package()` finds the artifacts we have built. Programs run in `node`
  (`CMAKE_CROSSCOMPILING_EMULATOR` and meson's `exe_wrapper`). `install(TARGETS)` only installs the `.js` loader of
  an executable, so after `cmake --install` _Accendino_ installs the matching `.wasm` module next to each installed `.js`;
* `PKG_CONFIG_LIBDIR` only contains the deploy prefix and the emscripten sysroot, never the host `.pc` files;
* platform packages can't satisfy a dependency: _Accendino_ files must build it from sources when `targetDistribId` is
  `emscripten`. For autotools based projects pass `--host=wasm32-unknown-emscripten` in the configure arguments.

## Building for the other macOS architecture

On macOS, `--targetArch=x86_64` on an Apple Silicon machine or `--targetArch=arm64` on an Intel one
cross compiles for the other architecture with Apple's clang:
* the cmake cross file sets `CMAKE_OSX_ARCHITECTURES`, `CMAKE_SYSTEM_NAME` (so `CMAKE_CROSSCOMPILING` is true) and
  ignores the Homebrew prefix; the meson one passes `-arch` to the compilers and linkers. Other builds (autotools,
  custom commands) get `-arch` in `CFLAGS`, `CXXFLAGS`, `OBJCFLAGS`, `OBJCXXFLAGS` and `LDFLAGS`, autotools projects
  building for arm64 on Intel also need `--host=aarch64-apple-darwin` in their configure arguments;
* x86_64 binaries run on Apple Silicon with Rosetta, so meson runs its checks for x86_64 without an exe wrapper;
* Homebrew only has libraries for the local architecture: `PKG_CONFIG_LIBDIR` doesn't contain its directories and
  _Accendino_ files must build the target libraries from sources when `crossCompilation` is true. Package keys stay
  `Darwin`, so Homebrew packages still provide the build tools (cmake, ninja, meson, ...);
* tools are built for the local architecture as `native:` artifacts, see
  [Tools for the build machine](#tools-for-the-build-machine).

Without cross compilation, `PKG_CONFIG_LIBDIR` contains Homebrew's `lib/pkgconfig` and `share/pkgconfig` (Homebrew
is found with `$HOMEBREW_PREFIX`, `/opt/homebrew` or `/usr/local`), as setting `PKG_CONFIG_LIBDIR` replaces the default
search path of Homebrew's `pkg-config`.

Universal binaries are made by building the project twice, once per architecture with a different `--prefix`, and
merging the results with `lipo`; _Accendino_ doesn't do this last step.

## Caching in CI

Some parts of a build can be kept between CI runs (with GitHub's `actions/cache` for instance).

### The tools directory

The `tools` directory of the project holds what _Accendino_ installs to build: emsdk, the meson and aqtinstall venvs,
Qt installed by aqtinstall. It only depends on the versions of these tools, so it can be cached. Each run lists the
tools it used, with their versions and settings, in `tools/accendino-tools.txt`:

```
emsdk 6.0.11
meson-latest 1.9.1
qt/linux-desktop-linux_gcc_64/6.12.0 6.12.0 linux_gcc_64 qtwebsockets
```

Versions like Qt's `latest` are resolved in this file, so it is known only after the run: restore the cache with a key
prefix, and save it with the hash of the file. Installed tools are detected without the build directory, an aqt Qt
already in the tools directory isn't installed again. `--pruneTools` removes what the run didn't use (an older Qt,
an older emsdk...), so that the saved cache doesn't grow; it only keeps the tools of the built targets.

```yaml
- uses: actions/cache/restore@v6
  id: tools
  with:
    path: work/tools
    key: tools-${{ runner.os }}-${{ matrix.cfg.descr }}-
    restore-keys: tools-${{ runner.os }}-${{ matrix.cfg.descr }}-

- run: accendino --work-dir=. --pruneTools ... freerdp.accendino

- uses: actions/cache/save@v6
  if: steps.tools.outputs.cache-matched-key != format('tools-{0}-{1}-{2}', runner.os, matrix.cfg.descr, hashFiles('work/tools/accendino-tools.txt'))
  with:
    path: work/tools
    key: tools-${{ runner.os }}-${{ matrix.cfg.descr }}-${{ hashFiles('work/tools/accendino-tools.txt') }}
```

### ccache

With `--ccache` the compilations go through [ccache](https://ccache.dev) (the `ccache` platform package is required).
The cache is in the `ccache` directory of the project, or in `$CCACHE_DIR` when it's set, and `CCACHE_BASEDIR` is the
project directory. How the compiler is wrapped depends on the artifact:
* cmake: `-DCMAKE_C_COMPILER_LAUNCHER=ccache` and `-DCMAKE_CXX_COMPILER_LAUNCHER=ccache`;
* meson and autotools: `CC` and `CXX` are prefixed with `ccache`. Meson cross builds take the compilers from the cross
  file, so they don't use ccache;
* custom commands only get the ccache settings (`CCACHE_DIR`, ...) in their environment;
* with emscripten, `EM_COMPILER_WRAPPER=ccache` makes `emcc` run clang through ccache.

`--ccache` is ignored on Windows. Turning it on reconfigures the artifacts (the configuration commands change); cmake
keeps the launcher in its cache when it is turned off, use `--refresh` to get rid of it.

The ccache directory changes with every build, it is cached with a new key per run and restored with the latest one:

```yaml
- uses: actions/cache@v6
  with:
    path: work/ccache
    key: ccache-${{ runner.os }}-${{ matrix.cfg.descr }}-${{ github.run_id }}
    restore-keys: ccache-${{ runner.os }}-${{ matrix.cfg.descr }}-
```

### Platform packages

`--cachePackage=<dir>` keeps the platform packages that _Accendino_ installs in `<dir>`, to install them from there in
the next runs. Each package manager able to do it has its own directory in `<dir>`, named after it (`<dir>/dpkg`...),
with an `accendino-packages.txt` file listing the cached packages: like the tools manifest, restore the cache with a
key prefix and save it with the hash of these files. The other package managers install without cache, with a warning.
Only `dpkg` (Debian and Ubuntu) can cache packages for now.

With `dpkg`, the `.deb` files of the installed packages are kept. When the cache is restored, the missing packages are
installed from these files, without downloading anything and without updating the package index (`apt-get update`). If
that fails (a package isn't in the cache, the runner image moved a dependency to another version...) _Accendino_
updates the package index and does a regular install, which adds the missing packages to the cache. After an install,
the cached packages that are not installed (older versions...) are removed so that the cache doesn't grow. `apt-get`
runs as root (with `sudo` when needed), the cache directory is given back to the user after an install.

The packages depend on the runner image, put its version in the key. `ImageOS` and `ImageVersion` are environment
variables of GitHub runners, not in the `env` context of the workflow, so they are read in a step:

```yaml
- id: image
  run: echo "key=packages-$ImageOS-$ImageVersion-${{ matrix.cfg.descr }}-" >> "$GITHUB_OUTPUT"

- uses: actions/cache/restore@v6
  id: packages
  with:
    path: pkg-cache
    key: ${{ steps.image.outputs.key }}
    restore-keys: ${{ steps.image.outputs.key }}

- run: accendino --cachePackage=pkg-cache ... freerdp.accendino

- uses: actions/cache/save@v6
  if: steps.packages.outputs.cache-matched-key != format('{0}{1}', steps.image.outputs.key, hashFiles('pkg-cache/*/accendino-packages.txt'))
  with:
    path: pkg-cache
    key: ${{ steps.image.outputs.key }}${{ hashFiles('pkg-cache/*/accendino-packages.txt') }}
```

### GitHub action

The `action.yml` at the root of the _Accendino_ repository does all this: it installs _Accendino_ and meson, restores
the tools, ccache and platform packages caches, builds with `--pruneTools --ccache --cachePackage=...` and saves the
caches (the tools and the packages only when their manifests changed, ccache and the packages even when the build
fails). With the packages cache on Linux, it doesn't run `apt-get update` itself, _Accendino_ does it when the packages
can't be installed from the cache. The packages cache key has the runner image (`ImageOS` and `ImageVersion`), or the
distribution and its version (from `/etc/os-release`) in a container:

```yaml
- uses: actions/checkout@v7
- uses: forgiare/accendino@master
  with:
    file: freerdp.accendino
    targets: freerdp3
    extra-args: --targetDistrib=mingw64
```

Its inputs are `file`, `targets`, `extra-args`, `work-dir` (`.accendino` in the workspace, it must stay in the
workspace), `project` (`ci`, given with `--project` so that the cached directories are known), `cache-tools`,
`ccache`, `cache-packages` (Linux only), `cache-key` (a hash of the file, targets and arguments by default, so each job of a matrix has its own caches)
and `python-version`. The `prefix` output is where the targets are installed.
