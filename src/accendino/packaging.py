''' binary packages (.deb for now) made from built artifacts '''
import os
import fnmatch
import re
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


def parseShlibsDepends(output: str) -> T.List[str]:
    ''' the dependencies of the shlibs:Depends=... line printed by dpkg-shlibdeps -O '''
    for line in output.splitlines():
        if line.startswith('shlibs:Depends='):
            return [d.strip() for d in line[len('shlibs:Depends='):].split(',') if d.strip()]
    return []


class PackageArtifact(BuildArtifact):
    ''' a binary package (.deb) of the files installed by some artifacts. The artifacts are installed again in a staging
        directory (like with DESTDIR), with the --prefix of the build: it must be where the package installs them
        (/opt/<project> for instance)
    '''

    def __init__(self, name: str, deps: T.List[str], packageName: str = None, version: str = None, revision: str = '1',
                 maintainer: str = None, description: str = None, packageFormat: str = 'auto', includeDeps: bool = False,
                 depends: T.Dict[str, T.List[str]] = {}, controlFields: T.Dict[str, str] = {},
                 scripts: T.Dict[str, str] = {}, distribSuffix: T.Union[bool, str] = True, strip: bool = True,
                 outputDir: str = None, section: str = 'misc', priority: str = 'optional', pkgs={},
                 files: T.List[str] = [], excludeFiles: T.List[str] = []) -> None:
        '''
            @param name: name of the artifact
            @param deps: the artifacts whose files are packaged, they are built before the package. Artifacts without
                         build (from platform packages) are skipped
            @param packageName: name of the package, name by default
            @param version: version of the package (upstream part)
            @param revision: Debian revision of the package (the part after the -)
            @param maintainer: the Maintainer field ('Name <email>')
            @param description: the first line is the synopsis, the next ones the extended description
            @param packageFormat: 'deb', or 'auto' to pick it from the target distribution
            @param includeDeps: also package the artifacts that the packaged ones depend on (recursively), when
                         they're built from sources
            @param depends: other dependencies of the package, as platform package dependencies keyed by
                         distribution ({'Ubuntu|Debian': ['xkb-data']}), the shared libraries dependencies are computed
            @param controlFields: other fields of the control file (Conflicts, Provides, Homepage, ...)
            @param scripts: maintainer scripts by name (preinst, postinst, prerm, postrm), their content
            @param distribSuffix: True to add ~<distrib><version> to the package version (1.0-1~ubuntu24.04), a
                         string to add it, False to add nothing
            @param strip: strip the debug symbols of the programs and libraries of a release build
            @param outputDir: where the package is written, the dist directory of the project by default
            @param files: only package these installed files: globs or directories, with the format strings
                         ({prefix}/bin/app-*, {prefix}/include), all the files of the artifacts when empty
            @param excludeFiles: don't package these files (same syntax), for instance the ones of other packages
                         made from the same artifacts
        '''
        pkgs = dict(pkgs)
        for k in DEBIAN_DISTRIBS:
            pkgs[k] = pkgs.get(k, []) + ['dpkg-dev', 'binutils']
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

        self.files = list(files)
        self.excludeFiles = list(excludeFiles)

        self.packageFile = None
        self.packagedArtifacts: T.List[BuildArtifact] = []

    def _packageFormat(self) -> T.Optional[str]:
        if self.packageFormat in ('deb',):
            return self.packageFormat
        if self.packageFormat == 'auto' and self.machine.targetDistrib in DEBIAN_DISTRIBS:
            return 'deb'
        return None

    def _checkSettings(self) -> bool:
        if self._packageFormat() != 'deb':
            logging.error(f'{self.name}: only .deb packages for Debian and Ubuntu are supported for now (format '
                          f'{self.packageFormat}, target {self.machine.targetDistrib})')
            return False

        if self.machine.distribId not in DEBIAN_DISTRIBS or self.machine.crossCompilation:
            logging.error(f'{self.name}: .deb packages are built on Debian or Ubuntu, without cross compilation')
            return False

        if self.machine.arch not in DEBIAN_ARCHS:
            logging.error(f'{self.name}: no Debian architecture for {self.machine.arch}')
            return False

        if not DEBIAN_PACKAGE_NAME_RE.match(self.packageName):
            logging.error(f'{self.name}: invalid Debian package name {self.packageName} (lower case letters, digits '
                          'and +.- only)')
            return False

        if not self.version:
            logging.error(f'{self.name}: the version of the package is missing')
            return False

        if not DEBIAN_VERSION_RE.match(self.debianVersion()):
            logging.error(f'{self.name}: invalid Debian version {self.debianVersion()}')
            return False

        if not self.maintainer:
            logging.error(f'{self.name}: the maintainer of the package is missing')
            return False

        unknown = set(self.scripts.keys()) - set(MAINTAINER_SCRIPTS)
        if unknown:
            logging.error(f'{self.name}: unknown maintainer scripts {", ".join(sorted(unknown))}')
            return False

        return True

    def debianVersion(self) -> str:
        suffix = self.distribSuffix
        if suffix is True:
            suffix = f'{self.machine.distribId.lower()}{self.machine.distribVersion}'
        return debianVersion(self.version, self.revision, suffix or None)

    def init(self, config) -> bool:
        if not BuildArtifact.init(self, config):
            return False

        if not self._checkSettings():
            return False

        outDir = self.outputDir or str(config.projectDir / 'dist')
        self.outputDir = self._expandConfigInString(outDir, config)
        version = self.debianVersion()
        version = version.split(':', 1)[-1]  # no epoch in file names
        self.packageFile = pathlib.Path(self.outputDir) / f'{self.packageName}_{version}_{DEBIAN_ARCHS[self.machine.arch]}.deb'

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
        settings = [self.packageName, self.debianVersion(), self.maintainer, self.description,
                    repr(sorted(self.depends.items())), repr(sorted(self.controlFields.items())),
                    repr(sorted(self.scripts.items())), self.section, self.priority, str(self.strip),
                    str(self.packageFile), str(self.includeDeps), repr(self.deps), repr(self.files),
                    repr(self.excludeFiles)]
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

    def _run(self, cmd: T.List[str], cwd=None) -> T.Optional[str]:
        ''' runs a command, logging it and its output in the log file, returns its standard output, None on error '''
        logging.debug(f'{self.name}: {" ".join(cmd)}')
        with open(self.logFile, 'at', encoding='utf8') as flog:
            flog.write(f'$ {" ".join(cmd)}\n')
            flog.flush()
            p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=flog, text=True, check=False)
            flog.write(p.stdout)
        if p.returncode != 0:
            self.showLogs(f'{self.name}: error running {" ".join(cmd)}')
            return None
        return p.stdout

    def _extraDepends(self) -> T.List[str]:
        ''' the depends of the distribution, {version} being the version of this package: other packages made with
            it can depend on the same version (otherpkg (= {version})) '''
        depends = treatPackageDeps(self.depends)
        (shortName, longName) = self.machine.packageKeys()
        ret = depends[longName] if longName in depends else depends.get(shortName, [])
        return [d.replace('{version}', self.debianVersion()) for d in ret if isinstance(d, str)]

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
        ''' the files in /etc and {prefix}/etc are configuration files: dpkg keeps them when they were modified '''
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
            path = os.path.join(debianDir, scriptName)
            with open(path, 'wt', encoding='utf8') as f:
                if not content.startswith('#!'):
                    f.write('#!/bin/sh\nset -e\n')
                f.write(content)
                if not content.endswith('\n'):
                    f.write('\n')
            os.chmod(path, 0o755)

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

        # dpkg-shlibdeps wants a debian/control file, and the files of the package in debian/<package>: it then knows
        # that the libraries found there belong to the package
        debianDir = os.path.join(self.buildDir, 'debian')
        rootDir = os.path.join(debianDir, self.packageName)
        if os.path.exists(debianDir):
            shutil.rmtree(debianDir)
        os.makedirs(rootDir)
        with open(os.path.join(debianDir, 'control'), 'wt', encoding='utf8') as f:
            f.write(f'Source: {self.packageName}\n\nPackage: {self.packageName}\nArchitecture: any\n')

        for artifact in artifacts:
            if not self._stageArtifact(config, artifact, rootDir):
                return False

        if not self._selectFiles(config, rootDir):
            return False

        elfFiles = self._elfFiles(rootDir)
        if self.strip and self.buildType != 'debug':
            if not self._stripFiles(elfFiles):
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
        if self._run(['dpkg-deb', '--root-owner-group', '--build', rootDir, str(self.packageFile)]) is None:
            return False

        logging.info(f'{self.name}: package written in {self.packageFile}')
        return self.createBuiltFile()
