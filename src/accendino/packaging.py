''' binary packages (.deb and .rpm) made from built artifacts '''
import os
import fnmatch
import re
import shlex
import shutil
import pathlib
import subprocess
import typing as T
from zenlog import log as logging

from accendino.builditems import BuildArtifact, DepsBuildArtifact
from accendino.utils import treatPackageDeps


# Debian architecture names of the accendino ones
DEBIAN_ARCHS = {
    'x86_64': 'amd64',
    'i686': 'i386',
    'arm64': 'arm64',
}

DEBIAN_DISTRIBS = ('Debian', 'Ubuntu',)

DEBIAN_PACKAGE_NAME_RE = re.compile(r'^[a-z0-9][a-z0-9+.-]+$')
DEBIAN_VERSION_RE = re.compile(r'^([0-9]+:)?[0-9][A-Za-z0-9.+~-]*$')

MAINTAINER_SCRIPTS = ('preinst', 'postinst', 'prerm', 'postrm',)

# rpm architecture names of the accendino ones
RPM_ARCHS = {
    'x86_64': 'x86_64',
    'i686': 'i686',
    'arm64': 'aarch64',
}

RPM_DISTRIBS = ('Fedora', 'Redhat',)

RPM_PACKAGE_NAME_RE = re.compile(r'^[A-Za-z0-9_+][A-Za-z0-9._+-]*$')
RPM_VERSION_RE = re.compile(r'^[A-Za-z0-9._+~^]+$')

# the scriptlets of rpm, and the ones used for the Debian maintainer scripts when they're not given
RPM_SCRIPTS = ('pre', 'post', 'preun', 'postun', 'pretrans', 'posttrans',)
DEBIAN_TO_RPM_SCRIPTS = {'preinst': 'pre', 'postinst': 'post', 'prerm': 'preun', 'postrm': 'postun'}

ELF_MAGIC = b'\x7fELF'


def isElfFile(path) -> bool:
    ''' tells if path is a regular file in the ELF format (programs, shared libraries, objects) '''
    if os.path.islink(path) or not os.path.isfile(path):
        return False
    try:
        with open(path, 'rb') as f:
            return f.read(4) == ELF_MAGIC
    except OSError:
        return False


def isSharedLibrary(path) -> bool:
    name = os.path.basename(path)
    return name.endswith('.so') or '.so.' in name


def debianVersion(version: str, revision: str, distribSuffix: T.Optional[str]) -> str:
    ''' <version>-<revision>[~<distribSuffix>] '''
    ret = f'{version}-{revision}' if revision else version
    if distribSuffix:
        ret += f'~{distribSuffix}'
    return ret


def debianDescription(description: str) -> str:
    ''' the Description field: the first line is the synopsis, the next ones the extended description (indented by a
        space, empty lines are ' .') '''
    lines = description.strip().splitlines() or ['']
    ret = [lines[0].strip()]
    for l in lines[1:]:
        l = l.rstrip()
        ret.append(f' {l}' if l.strip() else ' .')
    return '\n'.join(ret)


def debianControl(fields: T.List[T.Tuple[str, str]]) -> str:
    ''' the content of a control file from its (name, value) fields, empty values are skipped '''
    return ''.join(f'{k}: {v}\n' for k, v in fields if v)


def mergeDepends(*lists: T.List[str]) -> T.List[str]:
    ''' the dependencies of several lists, each package (by its name and alternatives) kept once '''
    ret = []
    seen = set()
    for l in lists:
        for d in l:
            d = d.strip()
            if d and d not in seen:
                seen.add(d)
                ret.append(d)
    return ret


def pathSelected(path: str, patterns: T.List[str]) -> bool:
    ''' tells if the installed path (/opt/app/bin/prog) is selected by one of the patterns: a glob (fnmatch, * also
        matches /) or a directory, selecting what's below it '''
    for p in patterns:
        p = p.rstrip('/')
        if fnmatch.fnmatchcase(path, p) or path.startswith(p + '/'):
            return True
    return False


def rpmDistribSuffix(distribId: str, distribVersion: str) -> T.Optional[str]:
    ''' the suffix of the release of the packages of a distribution, like %{dist} without the dot: fc45, el9 '''
    major = distribVersion.split('.', 1)[0]
    if distribId == 'Fedora':
        return f'fc{major}'
    if distribId == 'Redhat':
        return f'el{major}'
    return None


def rpmEpochVersion(version: str) -> T.Tuple[T.Optional[str], str]:
    ''' splits [<epoch>:]<version> '''
    if ':' in version:
        epoch, version = version.split(':', 1)
        return (epoch, version)
    return (None, version)


def rpmRelease(revision: str, distribSuffix: T.Optional[str]) -> str:
    ''' <revision>[.<distribSuffix>] '''
    ret = revision or '1'
    if distribSuffix:
        ret += f'.{distribSuffix}'
    return ret


def specEscape(value: str) -> str:
    ''' a string in a spec file, without macro expansion '''
    return value.replace('%', '%%')


def specPath(path: str) -> str:
    ''' a path in the %files section: no globbing nor macro expansion, quoted when it has spaces '''
    ret = specEscape(path)
    for c in '\\[]*?{}':
        ret = ret.replace(c, '\\' + c)
    if ' ' in ret or '\t' in ret or '"' in ret:
        ret = '"' + ret.replace('"', '\\"') + '"'
    return ret


def parseShlibsDepends(output: str) -> T.List[str]:
    ''' the dependencies of the shlibs:Depends=... line printed by dpkg-shlibdeps -O '''
    for line in output.splitlines():
        if line.startswith('shlibs:Depends='):
            return [d.strip() for d in line[len('shlibs:Depends='):].split(',') if d.strip()]
    return []


class PackageArtifact(BuildArtifact):
    ''' a binary package (.deb or .rpm) of the files installed by some artifacts. The artifacts are installed again in
        a staging directory (like with DESTDIR), with the --prefix of the build: it must be where the package installs
        them (/opt/<project> for instance)
    '''

    def __init__(self, name: str, deps: T.List[str], packageName: str = None, version: str = None, revision: str = '1',
                 maintainer: str = None, description: str = None, packageFormat: str = 'auto', includeDeps: bool = False,
                 depends: T.Dict[str, T.List[str]] = {}, controlFields: T.Dict[str, str] = {},
                 scripts: T.Dict[str, str] = {}, distribSuffix: T.Union[bool, str] = True, strip: bool = True,
                 outputDir: str = None, section: str = 'misc', priority: str = 'optional', pkgs={},
                 files: T.List[str] = [], excludeFiles: T.List[str] = [], packageLicense: str = None,
                 rpmFields: T.Dict[str, str] = {}) -> None:
        '''
            @param name: name of the artifact
            @param deps: the artifacts whose files are packaged, they are built before the package. Artifacts without
                         build (from platform packages) are skipped
            @param packageName: name of the package, name by default
            @param version: version of the package (upstream part), [<epoch>:]<version>
            @param revision: Debian revision of the package (the part after the -), the start of the rpm release
            @param maintainer: the Maintainer field ('Name <email>'), Packager for rpm
            @param description: the first line is the synopsis, the next ones the extended description
            @param packageFormat: 'deb', 'rpm', or 'auto' to pick it from the target distribution
            @param includeDeps: also package the artifacts that the packaged ones depend on (recursively), when
                         they're built from sources
            @param depends: other dependencies of the package, as platform package dependencies keyed by
                         distribution ({'Ubuntu|Debian': ['xkb-data']}), the shared libraries dependencies are computed
            @param controlFields: other fields of the control file of a .deb (Conflicts, Provides, Homepage, ...)
            @param scripts: maintainer scripts by name (preinst, postinst, prerm, postrm), their content. rpm packages
                         use the rpm scriptlets (pre, post, preun, postun, pretrans, posttrans), the Debian ones
                         otherwise (postinst for post, ...)
            @param distribSuffix: True to add the distribution to the package version (1.0-1~ubuntu24.04,
                         1.0-1.fc45), a string to add it, False to add nothing
            @param strip: strip the debug symbols of the programs and libraries of a release build
            @param outputDir: where the package is written, the dist directory of the project by default
            @param files: only package these installed files: globs or directories, with the format strings
                         ({prefix}/bin/app-*, {prefix}/include), all the files of the artifacts when empty
            @param excludeFiles: don't package these files (same syntax), for instance the ones of other packages
                         made from the same artifacts
            @param packageLicense: the License of a rpm package (a SPDX expression)
            @param rpmFields: other tags of the spec file of a rpm (URL, Conflicts, Provides, ...), the Homepage of
                         controlFields is the URL by default
        '''
        pkgs = dict(pkgs)
        for k in DEBIAN_DISTRIBS:
            pkgs[k] = pkgs.get(k, []) + ['dpkg-dev', 'binutils']
        for k in RPM_DISTRIBS:
            pkgs[k] = pkgs.get(k, []) + ['rpm-build', 'binutils']
        BuildArtifact.__init__(self, name, deps, None, pkgs=pkgs, toolchainArtifacts=[])

        self.packageName = packageName or name
        self.version = version
        self.revision = revision
        self.maintainer = maintainer
        self.description = description or self.packageName
        self.packageFormat = packageFormat
        self.includeDeps = includeDeps
        self.depends = depends
        self.controlFields = dict(controlFields)
        self.scripts = dict(scripts)
        self.distribSuffix = distribSuffix
        self.strip = strip
        self.outputDir = outputDir
        self.section = section
        self.priority = priority
        self.packageLicense = packageLicense
        self.rpmFields = dict(rpmFields)

        self.files = list(files)
        self.excludeFiles = list(excludeFiles)

        self.packageFile = None
        self.packagedArtifacts: T.List[BuildArtifact] = []

    def _packageFormat(self) -> T.Optional[str]:
        if self.packageFormat in ('deb', 'rpm',):
            return self.packageFormat
        if self.packageFormat == 'auto':
            if self.machine.targetDistrib in DEBIAN_DISTRIBS:
                return 'deb'
            if self.machine.targetDistrib in RPM_DISTRIBS:
                return 'rpm'
        return None

    def _checkSettings(self) -> bool:
        fmt = self._packageFormat()
        if fmt is None:
            logging.error(f'{self.name}: no package format for {self.machine.targetDistrib} (format {self.packageFormat}),'
                          ' .deb packages are made for Debian and Ubuntu, .rpm for Fedora and Redhat')
            return False

        (distribs, archs) = (DEBIAN_DISTRIBS, DEBIAN_ARCHS) if fmt == 'deb' else (RPM_DISTRIBS, RPM_ARCHS)
        if self.machine.distribId not in distribs or self.machine.crossCompilation:
            logging.error(f'{self.name}: .{fmt} packages are built on {" or ".join(distribs)}, without cross compilation')
            return False

        if self.machine.arch not in archs:
            logging.error(f'{self.name}: no {fmt} architecture for {self.machine.arch}')
            return False

        if not self.version:
            logging.error(f'{self.name}: the version of the package is missing')
            return False

        if not self.maintainer:
            logging.error(f'{self.name}: the maintainer of the package is missing')
            return False

        unknown = set(self.scripts.keys()) - set(MAINTAINER_SCRIPTS) - set(RPM_SCRIPTS)
        if unknown:
            logging.error(f'{self.name}: unknown maintainer scripts {", ".join(sorted(unknown))}')
            return False

        if fmt == 'deb':
            if not DEBIAN_PACKAGE_NAME_RE.match(self.packageName):
                logging.error(f'{self.name}: invalid Debian package name {self.packageName} (lower case letters, '
                              'digits and +.- only)')
                return False

            if not DEBIAN_VERSION_RE.match(self.debianVersion()):
                logging.error(f'{self.name}: invalid Debian version {self.debianVersion()}')
                return False
        else:
            if not RPM_PACKAGE_NAME_RE.match(self.packageName):
                logging.error(f'{self.name}: invalid rpm package name {self.packageName}')
                return False

            (epoch, version) = rpmEpochVersion(self.version)
            if (epoch is not None and not epoch.isdigit()) or not RPM_VERSION_RE.match(version) or \
                    not RPM_VERSION_RE.match(self.rpmRelease()):
                logging.error(f'{self.name}: invalid rpm version {self.rpmVersion()} (no - in the version and the '
                              'revision)')
                return False

        return True

    def _distribSuffix(self, fmt: str) -> T.Optional[str]:
        suffix = self.distribSuffix
        if suffix is True:
            if fmt == 'deb':
                suffix = f'{self.machine.distribId.lower()}{self.machine.distribVersion}'
            else:
                suffix = rpmDistribSuffix(self.machine.distribId, self.machine.distribVersion)
        return suffix or None

    def debianVersion(self) -> str:
        return debianVersion(self.version, self.revision, self._distribSuffix('deb'))

    def rpmRelease(self) -> str:
        return rpmRelease(self.revision, self._distribSuffix('rpm'))

    def rpmVersion(self) -> str:
        ''' [<epoch>:]<version>-<release> '''
        return f'{self.version}-{self.rpmRelease()}'

    def packageVersion(self) -> str:
        ''' the full version of the package in the format of the target '''
        return self.rpmVersion() if self._packageFormat() == 'rpm' else self.debianVersion()

    def _packageFileName(self) -> str:
        if self._packageFormat() == 'rpm':
            (_epoch, version) = rpmEpochVersion(self.version)
            return f'{self.packageName}-{version}-{self.rpmRelease()}.{RPM_ARCHS[self.machine.arch]}.rpm'

        version = self.debianVersion().split(':', 1)[-1]  # no epoch in file names
        return f'{self.packageName}_{version}_{DEBIAN_ARCHS[self.machine.arch]}.deb'

    def init(self, config) -> bool:
        if not BuildArtifact.init(self, config):
            return False

        if not self._checkSettings():
            return False

        outDir = self.outputDir or str(config.projectDir / 'dist')
        self.outputDir = self._expandConfigInString(outDir, config)
        self.packageFile = pathlib.Path(self.outputDir) / self._packageFileName()

        prefix = pathlib.PurePath(self.machine.prefix)
        if str(config.projectDir) in str(prefix) or str(pathlib.Path.home()) in str(prefix):
            logging.warning(f'{self.name}: the package installs in {prefix}, set --prefix to where it should install '
                            '(/opt/<project> for instance)')
        return True

    def checkout(self, _config) -> bool:
        # no sources
        return True

    def prepare(self, config) -> bool:
        # the settings of the package are saved with the prepare state: a change rebuilds the package
        settings = [self.packageName, self.packageVersion(), self.maintainer, self.description,
                    repr(sorted(self.depends.items())), repr(sorted(self.controlFields.items())),
                    repr(sorted(self.scripts.items())), self.section, self.priority, str(self.strip),
                    str(self.packageFile), str(self.includeDeps), repr(self.deps), repr(self.files),
                    repr(self.excludeFiles), str(self.packageLicense), repr(sorted(self.rpmFields.items()))]
        self.prepareDumpCmds = [(settings, '{builddir}', 'package settings')]
        return BuildArtifact.prepare(self, config)

    def _collectArtifacts(self, config) -> T.Optional[T.List[BuildArtifact]]:
        ''' the artifacts to package, in the order of the dependencies '''
        ret = []
        seen = set()

        def add(depName, explicit):
            artifact = config.getBuildItem(depName)
            if artifact is None:
                if explicit:
                    logging.error(f'{self.name}: unknown artifact {depName}')
                    return False
                return True

            if id(artifact) in seen:
                return True
            seen.add(id(artifact))

            if self.includeDeps:
                for d in artifact.deps:
                    if not add(d, False):
                        return False

            if isinstance(artifact, BuildArtifact) and not isinstance(artifact, PackageArtifact):
                ret.append(artifact)
            elif not isinstance(artifact, DepsBuildArtifact):
                logging.debug(f'{self.name}: {artifact.name} is not packaged')
            return True

        for d in self.deps:
            if not add(d, True):
                return None
        return ret

    def _stageArtifact(self, config, artifact: BuildArtifact, stagingDir: str) -> bool:
        logging.debug(f'{self.name}: installing {artifact.name} in {stagingDir}')
        if not artifact.stagedInstall(config, stagingDir):
            logging.error(f'{self.name}: staged install of {artifact.name} failed, check logs in {artifact.logFile}')
            return False
        return True

    def _run(self, cmd: T.List[str], cwd=None, showErrors=True) -> T.Optional[str]:
        ''' runs a command, logging it and its output in the log file, returns its standard output, None on error '''
        logging.debug(f'{self.name}: {" ".join(cmd)}')
        with open(self.logFile, 'at', encoding='utf8') as flog:
            flog.write(f'$ {" ".join(cmd)}\n')
            flog.flush()
            p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=flog, text=True, check=False)
            flog.write(p.stdout)
        if p.returncode != 0:
            if showErrors:
                self.showLogs(f'{self.name}: error running {" ".join(cmd)}')
            return None
        return p.stdout

    def _extraDepends(self) -> T.List[str]:
        ''' the depends of the distribution, {version} being the version of this package: other packages made with
            it can depend on the same version (otherpkg (= {version}), otherpkg = {version} for rpm) '''
        depends = treatPackageDeps(self.depends)
        (shortName, longName) = self.machine.packageKeys()
        ret = depends[longName] if longName in depends else depends.get(shortName, [])
        return [d.replace('{version}', self.packageVersion()) for d in ret if isinstance(d, str)]

    def _selectFiles(self, config, rootDir: str) -> bool:
        ''' removes from the staging directory the files that files / excludeFiles don't select, and the directories
            left empty '''
        if not self.files and not self.excludeFiles:
            return True

        files = [self._expandConfigInString(f, config) for f in self.files]
        excludeFiles = [self._expandConfigInString(f, config) for f in self.excludeFiles]
        kept = 0
        matched = set()
        for dirPath, dirs, entries in os.walk(rootDir):
            # symlinks to directories are files of the package too
            for f in entries + [d for d in dirs if os.path.islink(os.path.join(dirPath, d))]:
                path = os.path.join(dirPath, f)
                installed = '/' + os.path.relpath(path, rootDir)
                selected = not files or pathSelected(installed, files)
                if selected and files:
                    matched.update(p for p in files if pathSelected(installed, [p]))
                if selected and not pathSelected(installed, excludeFiles):
                    kept += 1
                else:
                    os.unlink(path)

        for p in files:
            if p not in matched:
                logging.warning(f'{self.name}: no installed file matches {p}')

        # the directories left empty, deepest first
        for dirPath, _dirs, _entries in sorted(os.walk(rootDir), key=lambda w: w[0].count(os.sep), reverse=True):
            if dirPath != rootDir and not os.path.islink(dirPath) and not os.listdir(dirPath):
                os.rmdir(dirPath)

        if not kept:
            logging.error(f'{self.name}: no file to package (files / excludeFiles select nothing)')
            return False
        return True

    def _elfFiles(self, rootDir: str) -> T.List[str]:
        ret = []
        for dirPath, _dirs, files in os.walk(rootDir):
            if os.path.basename(dirPath) == 'DEBIAN':
                continue
            for f in files:
                path = os.path.join(dirPath, f)
                if isElfFile(path):
                    ret.append(path)
        return sorted(ret)

    def _stripFiles(self, elfFiles: T.List[str]) -> bool:
        for f in elfFiles:
            if isSharedLibrary(f):
                cmd = ['strip', '--strip-unneeded', '--remove-section=.comment', '--remove-section=.note', f]
            elif f.endswith('.o') or f.endswith('.a'):
                continue
            else:
                cmd = ['strip', '--remove-section=.comment', '--remove-section=.note', f]
            if self._run(cmd) is None:
                return False
        return True

    def _installedSize(self, rootDir: str) -> int:
        ''' in KiB, like dpkg-gencontrol '''
        total = 0
        for dirPath, dirs, files in os.walk(rootDir):
            if os.path.basename(dirPath) == 'DEBIAN':
                continue
            total += len(dirs)
            for f in files:
                path = os.path.join(dirPath, f)
                total += 1 if os.path.islink(path) else (os.lstat(path).st_size + 1023) // 1024
        return total

    def _conffiles(self, rootDir: str) -> T.List[str]:
        ''' the files in /etc and {prefix}/etc are configuration files: dpkg / rpm keep them when they were modified '''
        ret = set()
        prefixEtc = os.path.join(str(self.machine.prefix).lstrip('/'), 'etc')
        for etcDir in ('etc', prefixEtc):
            for dirPath, _dirs, files in os.walk(os.path.join(rootDir, etcDir)):
                for f in files:
                    path = os.path.join(dirPath, f)
                    if not os.path.islink(path):
                        ret.add('/' + os.path.relpath(path, rootDir))
        return sorted(ret)

    @staticmethod
    def _fixPermissions(rootDir: str) -> None:
        ''' the files of a package are not writable by the group and the others, whatever the umask of the build was,
            and directories are 0755 '''
        for dirPath, dirs, files in os.walk(rootDir):
            for d in dirs:
                path = os.path.join(dirPath, d)
                if not os.path.islink(path):
                    os.chmod(path, 0o755)
            for f in files:
                path = os.path.join(dirPath, f)
                if not os.path.islink(path):
                    os.chmod(path, os.lstat(path).st_mode & 0o7755)
        os.chmod(rootDir, 0o755)

    def _writeDebianDir(self, rootDir: str, shlibsDepends: T.List[str], elfFiles: T.List[str]) -> None:
        debianDir = os.path.join(rootDir, 'DEBIAN')
        os.makedirs(debianDir, exist_ok=True)

        depends = mergeDepends(shlibsDepends, self._extraDepends())
        fields = [
            ('Package', self.packageName),
            ('Version', self.debianVersion()),
            ('Architecture', DEBIAN_ARCHS[self.machine.arch]),
            ('Maintainer', self.maintainer),
            ('Installed-Size', str(self._installedSize(rootDir))),
            ('Depends', ', '.join(depends)),
            ('Section', self.section),
            ('Priority', self.priority),
        ]
        fields += list(self.controlFields.items())
        fields.append(('Description', debianDescription(self.description)))
        with open(os.path.join(debianDir, 'control'), 'wt', encoding='utf8') as f:
            f.write(debianControl(fields))

        conffiles = self._conffiles(rootDir)
        if conffiles:
            with open(os.path.join(debianDir, 'conffiles'), 'wt', encoding='utf8') as f:
                f.write(''.join(f'{c}\n' for c in conffiles))

        # shared libraries in the directories of the dynamic linker: update its cache
        prefix = str(self.machine.prefix)
        if prefix in ('/usr', '/usr/local') and any(isSharedLibrary(f) for f in elfFiles):
            with open(os.path.join(debianDir, 'triggers'), 'wt', encoding='utf8') as f:
                f.write('activate-noawait ldconfig\n')

        for scriptName, content in self.scripts.items():
            if scriptName not in MAINTAINER_SCRIPTS:
                continue
            path = os.path.join(debianDir, scriptName)
            with open(path, 'wt', encoding='utf8') as f:
                if not content.startswith('#!'):
                    f.write('#!/bin/sh\nset -e\n')
                f.write(content)
                if not content.endswith('\n'):
                    f.write('\n')
            os.chmod(path, 0o755)

    def _buildDeb(self, config, artifacts: T.List[BuildArtifact]) -> bool:
        # dpkg-shlibdeps wants a debian/control file, and the files of the package in debian/<package>: it then knows
        # that the libraries found there belong to the package
        debianDir = os.path.join(self.buildDir, 'debian')
        rootDir = os.path.join(debianDir, self.packageName)
        if os.path.exists(debianDir):
            shutil.rmtree(debianDir)
        os.makedirs(rootDir)
        with open(os.path.join(debianDir, 'control'), 'wt', encoding='utf8') as f:
            f.write(f'Source: {self.packageName}\n\nPackage: {self.packageName}\nArchitecture: any\n')

        elfFiles = self._stageFiles(config, artifacts, rootDir)
        if elfFiles is None:
            return False

        shlibsDepends = []
        binaries = [f for f in elfFiles if not (f.endswith('.o') or f.endswith('.a'))]
        if binaries:
            # the directories of the packaged libraries, they may not be in the RPATH of the binaries
            libDirs = sorted(set(os.path.dirname(f) for f in binaries if isSharedLibrary(f)))
            out = self._run(['dpkg-shlibdeps', '-O'] + [f'-l{os.path.relpath(d, self.buildDir)}' for d in libDirs] +
                            [os.path.relpath(f, self.buildDir) for f in binaries], cwd=self.buildDir)
            if out is None:
                logging.error(f'{self.name}: unable to compute the dependencies of the package, a library may come from '
                              'an artifact that is not packaged (see includeDeps)')
                return False
            shlibsDepends = parseShlibsDepends(out)

        self._fixPermissions(rootDir)
        self._writeDebianDir(rootDir, shlibsDepends, elfFiles)

        os.makedirs(self.outputDir, exist_ok=True)
        return self._run(['dpkg-deb', '--root-owner-group', '--build', rootDir, str(self.packageFile)]) is not None

    def _rpmScripts(self) -> T.Dict[str, str]:
        ''' the rpm scriptlets: the rpm ones of scripts, and the Debian ones for the missing ones '''
        ret = {k: v for k, v in self.scripts.items() if k in RPM_SCRIPTS}
        for debName, rpmName in DEBIAN_TO_RPM_SCRIPTS.items():
            if debName in self.scripts and rpmName not in ret:
                ret[rpmName] = self.scripts[debName]
        return ret

    @staticmethod
    def _systemDirOwners(path: str) -> T.List[str]:
        ''' the packages of the build machine owning the directory path '''
        p = subprocess.run(['rpm', '-qf', '--queryformat', '%{NAME}\n', path], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, text=True, check=False)
        if p.returncode != 0:
            return []
        return [l.strip() for l in p.stdout.splitlines() if l.strip()]

    def _ownedDirs(self, rootDir: str, dirOwners=None) -> T.List[str]:
        ''' the directories the package owns: the ones that no other package of the build machine owns (/opt, /usr/bin
            belong to filesystem for instance) '''
        dirOwners = dirOwners or self._systemDirOwners
        ret = []
        for dirPath, dirs, _files in os.walk(rootDir):
            for d in dirs:
                path = os.path.join(dirPath, d)
                if os.path.islink(path):
                    continue
                installed = '/' + os.path.relpath(path, rootDir)
                owners = [o for o in dirOwners(installed) if o != self.packageName]
                if not owners:
                    ret.append(installed)
        return sorted(ret)

    def _rpmSpec(self, rootDir: str, dirOwners=None) -> str:
        ''' the spec file of the package, its %install copies rootDir '''
        (epoch, version) = rpmEpochVersion(self.version)
        lines = self.description.strip().splitlines() or [self.packageName]
        summary = lines[0].strip()
        description = '\n'.join(l.rstrip() for l in lines[1:]).strip() or summary

        licenseExpr = self.packageLicense
        if not licenseExpr:
            logging.warning(f'{self.name}: no license given for the rpm package')
            licenseExpr = 'LicenseRef-Unspecified'

        fields = dict(self.rpmFields)
        if 'Homepage' in self.controlFields and 'URL' not in fields:
            fields['URL'] = self.controlFields['Homepage']

        ret = [
            '# generated by accendino: the files are already installed, no debuginfo package nor post-processing',
            '%global debug_package %{nil}',
            '%global _build_id_links none',
            '%global __os_install_post %{nil}',
            '%global __arch_install_post %{nil}',
            '',
            f'Name: {self.packageName}',
        ]
        if epoch is not None:
            ret.append(f'Epoch: {epoch}')
        ret += [
            f'Version: {version}',
            f'Release: {self.rpmRelease()}',
            f'Summary: {specEscape(summary)}',
            f'License: {specEscape(licenseExpr)}',
            f'Packager: {specEscape(self.maintainer)}',
        ]
        ret += [f'{k}: {specEscape(v)}' for k, v in fields.items() if v]
        ret += [f'Requires: {specEscape(d)}' for d in self._extraDepends()]
        ret += ['', '%description', specEscape(description), '']

        ret += ['%install', 'mkdir -p %{buildroot}', f'cp -a {specEscape(shlex.quote(rootDir + "/."))} %{{buildroot}}/', '']

        conffiles = set(self._conffiles(rootDir))
        ret += ['%files', '%defattr(-,root,root,-)']
        ret += [f'%dir {specPath(d)}' for d in self._ownedDirs(rootDir, dirOwners)]
        files = []
        for dirPath, dirs, entries in os.walk(rootDir):
            for f in entries + [d for d in dirs if os.path.islink(os.path.join(dirPath, d))]:
                files.append('/' + os.path.relpath(os.path.join(dirPath, f), rootDir))
        for f in sorted(files):
            ret.append(f'%config(noreplace) {specPath(f)}' if f in conffiles else specPath(f))

        for scriptName, content in self._rpmScripts().items():
            ret.append('')
            scriptLines = content.splitlines()
            if scriptLines and scriptLines[0].startswith('#!'):
                ret.append(f'%{scriptName} -p {scriptLines[0][2:].strip()}')
                scriptLines = scriptLines[1:]
            else:
                ret.append(f'%{scriptName}')
            ret += [specEscape(l) for l in scriptLines]

        return '\n'.join(ret) + '\n'

    def _checkRpmRequires(self) -> None:
        ''' warns about the computed requirements of the package that the build machine can't satisfy: libraries of
            the prefix that are not packaged for instance '''
        requires = self._run(['rpm', '-qp', '--requires', str(self.packageFile)], showErrors=False)
        provides = self._run(['rpm', '-qp', '--provides', str(self.packageFile)], showErrors=False)
        if requires is None or provides is None:
            return

        provided = set(l.split(' ', 1)[0] for l in provides.splitlines())
        # the depends are given, they can be other packages made with this one
        explicit = set(' '.join(d.split()) for d in self._extraDepends())
        missing = []
        for req in requires.splitlines():
            req = req.strip()
            name = req.split(' ', 1)[0]
            if not req or name.startswith('rpmlib(') or name in provided or name.startswith('/') or req in explicit:
                continue
            p = subprocess.run(['rpm', '-q', '--whatprovides', req], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, check=False)
            if p.returncode != 0:
                missing.append(req)

        if missing:
            logging.warning(f'{self.name}: nothing installed provides {", ".join(missing)}, a library may come from an '
                            'artifact that is not packaged (see includeDeps)')

    def _buildRpm(self, config, artifacts: T.List[BuildArtifact]) -> bool:
        rpmDir = os.path.join(self.buildDir, 'rpm')
        rootDir = os.path.join(rpmDir, 'root')
        if os.path.exists(rpmDir):
            shutil.rmtree(rpmDir)
        os.makedirs(rootDir)

        if self._stageFiles(config, artifacts, rootDir) is None:
            return False

        self._fixPermissions(rootDir)
        specFile = os.path.join(rpmDir, f'{self.packageName}.spec')
        with open(specFile, 'wt', encoding='utf8') as f:
            f.write(self._rpmSpec(rootDir))

        os.makedirs(self.outputDir, exist_ok=True)
        # the requirements (libraries, interpreters, pkgconfig...) are computed by rpmbuild
        cmd = ['rpmbuild', '-bb',
               '--define', f'_topdir {os.path.join(rpmDir, "top")}',
               '--define', f'_rpmdir {self.outputDir}',
               '--define', '_build_name_fmt %%{NAME}-%%{VERSION}-%%{RELEASE}.%%{ARCH}.rpm',
               specFile]
        if self._run(cmd) is None:
            return False

        if not os.path.isfile(self.packageFile):
            logging.error(f'{self.name}: rpmbuild did not write {self.packageFile}')
            return False

        self._checkRpmRequires()
        return True

    def _stageFiles(self, config, artifacts: T.List[BuildArtifact], rootDir: str) -> T.Optional[T.List[str]]:
        ''' installs the artifacts in rootDir, keeps the selected files and strips them, returns the ELF files '''
        for artifact in artifacts:
            if not self._stageArtifact(config, artifact, rootDir):
                return None

        if not self._selectFiles(config, rootDir):
            return None

        elfFiles = self._elfFiles(rootDir)
        if self.strip and self.buildType != 'debug':
            if not self._stripFiles(elfFiles):
                return None
        return elfFiles

    def build(self, config) -> bool:
        if os.path.isfile(self.builtFile) and os.path.isfile(self.packageFile):
            logging.debug(f'package {self.packageFile} already built')
            return True

        artifacts = self._collectArtifacts(config)
        if artifacts is None:
            return False
        if not artifacts:
            logging.error(f'{self.name}: no artifact to package')
            return False

        if self._packageFormat() == 'rpm':
            ok = self._buildRpm(config, artifacts)
        else:
            ok = self._buildDeb(config, artifacts)
        if not ok:
            return False

        logging.info(f'{self.name}: package written in {self.packageFile}')
        return self.createBuiltFile()
