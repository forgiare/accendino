import os
import sys
import tempfile
import unittest
from accendino.builditems import BuildArtifact, CargoBuildArtifact, CARGO_INSTALL_SCRIPT
from accendino.machine import Machine
from accendino.packaging import PackageArtifact, debianVersion, debianDescription, debianControl, mergeDepends, \
    parseShlibsDepends, isElfFile, isSharedLibrary, pathSelected, rpmDistribSuffix, rpmEpochVersion, rpmRelease, \
    specPath


class TestPackagingHelpers(unittest.TestCase):

    def testDebianVersion(self):
        self.assertEqual(debianVersion('1.0.0', '1', 'ubuntu24.04'), '1.0.0-1~ubuntu24.04')
        self.assertEqual(debianVersion('1.0.0', '2', None), '1.0.0-2')
        self.assertEqual(debianVersion('2:1.0', '', None), '2:1.0')

    def testDescription(self):
        self.assertEqual(debianDescription('short'), 'short')
        self.assertEqual(debianDescription('short\nlong line\n\nother paragraph\n'),
                         'short\n long line\n .\n other paragraph')

    def testControl(self):
        self.assertEqual(debianControl([('Package', 'p'), ('Depends', ''), ('Version', '1.0-1')]),
                         'Package: p\nVersion: 1.0-1\n')

    def testDepends(self):
        out = 'dpkg-shlibdeps: warning: something\nshlibs:Depends=libc6 (>= 2.34), zlib1g (>= 1:1.1.4)\n'
        self.assertEqual(parseShlibsDepends(out), ['libc6 (>= 2.34)', 'zlib1g (>= 1:1.1.4)'])
        self.assertEqual(parseShlibsDepends(''), [])
        self.assertEqual(mergeDepends(['libc6 (>= 2.34)', 'zlib1g'], ['zlib1g', 'xkb-data']),
                         ['libc6 (>= 2.34)', 'zlib1g', 'xkb-data'])

    def testFiles(self):
        self.assertTrue(isSharedLibrary('/x/libfoo.so'))
        self.assertTrue(isSharedLibrary('/x/libfoo.so.1.2'))
        self.assertFalse(isSharedLibrary('/x/foo.solver'))
        self.assertFalse(isSharedLibrary('/x/libfoo.a'))

        with tempfile.TemporaryDirectory() as d:
            elf = os.path.join(d, 'elf')
            with open(elf, 'wb') as f:
                f.write(b'\x7fELF\x02\x01')
            text = os.path.join(d, 'text')
            with open(text, 'wt', encoding='utf8') as f:
                f.write('#!/bin/sh\n')
            link = os.path.join(d, 'link')
            os.symlink(elf, link)

            self.assertTrue(isElfFile(elf))
            self.assertFalse(isElfFile(text))
            self.assertFalse(isElfFile(link))
            self.assertFalse(isElfFile(d))


    def testPathSelected(self):
        self.assertTrue(pathSelected('/opt/x/bin/app-a', ['/opt/x/bin/app-*']))
        # * matches / too
        self.assertTrue(pathSelected('/opt/x/lib/a/b.so', ['/opt/x/lib/*.so']))
        # a directory selects what's below it, not what only starts with its name
        self.assertTrue(pathSelected('/opt/x/include/a/b.h', ['/opt/x/include']))
        self.assertTrue(pathSelected('/opt/x/include/a/b.h', ['/opt/x/include/']))
        self.assertFalse(pathSelected('/opt/x/include2/b.h', ['/opt/x/include']))
        self.assertFalse(pathSelected('/opt/x/bin/other', ['/opt/x/bin/app-*', '/opt/x/include']))
        self.assertFalse(pathSelected('/opt/x/bin/app', []))


class TestRpmHelpers(unittest.TestCase):

    def testVersions(self):
        self.assertEqual(rpmDistribSuffix('Fedora', '45'), 'fc45')
        self.assertEqual(rpmDistribSuffix('Redhat', '9.4'), 'el9')
        self.assertIsNone(rpmDistribSuffix('Ubuntu', '24.04'))
        self.assertEqual(rpmEpochVersion('2:1.0'), ('2', '1.0'))
        self.assertEqual(rpmEpochVersion('1.0'), (None, '1.0'))
        self.assertEqual(rpmRelease('1', 'fc45'), '1.fc45')
        self.assertEqual(rpmRelease('', None), '1')

    def testSpecPath(self):
        self.assertEqual(specPath('/opt/x/bin/prog'), '/opt/x/bin/prog')
        self.assertEqual(specPath('/opt/x/50%'), '/opt/x/50%%')
        self.assertEqual(specPath('/opt/x/a[1]*'), '/opt/x/a\\[1\\]\\*')
        self.assertEqual(specPath('/opt/x/with space'), '"/opt/x/with space"')


class TestStagedInstall(unittest.TestCase):

    def testDefault(self):
        item = BuildArtifact('item', [], None)
        item.build_cmds = [
            (['make', '-C', '{builddir}', '-j4', 'all'], '{builddir}', 'building'),
            (['make', '-C', '{builddir}', '-j4', 'install'], '{builddir}', 'installing'),
            (['cmake', '--install', '{builddir}', '--config', 'Release'], '{builddir}', 'installing'),
        ]
        cmds = item.stagedInstallCmds(None, '/stage')
        self.assertEqual(len(cmds), 2)
        # make is given DESTDIR on its command line, a Makefile may set it
        self.assertEqual(cmds[0][0], ['make', '-C', '{builddir}', '-j4', 'install', 'DESTDIR=/stage',
                                      'INSTALL_ROOT=/stage'])
        self.assertEqual(cmds[1][0], ['cmake', '--install', '{builddir}', '--config', 'Release'])
        self.assertEqual(item.stagedInstallEnv('/stage')['DESTDIR'], '/stage')
        # the build commands are unchanged
        self.assertEqual(item.build_cmds[1][0], ['make', '-C', '{builddir}', '-j4', 'install'])

    def testCargo(self):
        item = CargoBuildArtifact('item', [], None)
        item.build_cmds = [(['cargo', 'install', '--path', '{srcdir}', '--root', '{prefix}', '--force', '--no-track',
                             '--profile', 'release'], '{builddir}', 'building and installing')]
        cmd = item.stagedInstallCmds(None, '/stage')[0][0]
        self.assertEqual(cmd[cmd.index('--root') + 1], '/stage{prefix_posix}')

        item = CargoBuildArtifact('item', [], None, capi=True)
        item.build_cmds = [(['cargo', 'cinstall', '--prefix', '{prefix_posix}'], '{builddir}', 'building and installing')]
        self.assertEqual(item.stagedInstallCmds(None, '/stage')[0][0][-2:], ['--destdir', '/stage'])

        item = CargoBuildArtifact('item', [], None, mode='workspace')
        item.build_cmds = [
            (['cargo', 'build'], '{builddir}', 'building'),
            ([sys.executable, '-c', CARGO_INSTALL_SCRIPT, '{prefix}/bin', 'a', 'b'], '{builddir}',
             'installing in {prefix}/bin'),
        ]
        cmds = item.stagedInstallCmds(None, '/stage')
        self.assertEqual(len(cmds), 1)
        self.assertEqual(cmds[0][0][3:], ['/stage{prefix}/bin', 'a', 'b'])


class TestPackageArtifact(unittest.TestCase):

    def _artifact(self, distrib='Ubuntu', distribVersion='24.04', **kwargs):
        kwargs.setdefault('version', '1.0')
        kwargs.setdefault('maintainer', 'Me <me@example.com>')
        item = PackageArtifact('pkg', ['a'], **kwargs)
        item.machine = Machine(distrib, distribVersion, distrib, 'x86_64', 'x86_64')
        return item

    def testSettings(self):
        self.assertTrue(self._artifact()._checkSettings())
        self.assertEqual(self._artifact().debianVersion(), '1.0-1~ubuntu24.04')
        self.assertEqual(self._artifact(distribSuffix=False).debianVersion(), '1.0-1')
        self.assertEqual(self._artifact(distribSuffix='bookworm', revision='3').debianVersion(), '1.0-3~bookworm')
        self.assertIn('dpkg-dev', self._artifact().pkgs['Debian'])

        self.assertFalse(self._artifact(distrib='Arch')._checkSettings())
        self.assertFalse(self._artifact(packageFormat='rpm')._checkSettings())
        self.assertFalse(self._artifact(packageName='Bad_Name')._checkSettings())
        self.assertFalse(self._artifact(version=None)._checkSettings())
        self.assertFalse(self._artifact(version='v1')._checkSettings())
        self.assertFalse(self._artifact(maintainer=None)._checkSettings())
        self.assertFalse(self._artifact(scripts={'postinstall': 'x'})._checkSettings())

    def testExtraDepends(self):
        item = self._artifact(depends={'Ubuntu|Debian': ['xkb-data'], 'Ubuntu 24.04': ['libfoo2'],
                                       'Fedora': ['other']})
        # like pkgs, the entry with the distribution version wins over the one without
        self.assertEqual(item._extraDepends(), ['libfoo2'])
        item = self._artifact(depends={'Ubuntu|Debian': ['xkb-data'], 'Fedora': ['other']})
        self.assertEqual(item._extraDepends(), ['xkb-data'])
        self.assertEqual(self._artifact()._extraDepends(), [])

    def testVersionInDepends(self):
        item = self._artifact(depends={'Ubuntu': ['base (= {version})', 'other']})
        self.assertEqual(item._extraDepends(), ['base (= 1.0-1~ubuntu24.04)', 'other'])

    def _selectFiles(self, **kwargs):
        ''' the files left by _selectFiles() in a staging directory, None when it fails '''
        item = self._artifact(**kwargs)
        item._expandConfigInString = lambda s, _config: s.replace('{prefix}', '/opt/x')
        with tempfile.TemporaryDirectory() as d:
            for f in ('opt/x/bin/app', 'opt/x/bin/app-gui', 'opt/x/lib/libapp.so.1', 'opt/x/include/app/app.h',
                      'etc/app.conf'):
                os.makedirs(os.path.dirname(os.path.join(d, f)), exist_ok=True)
                with open(os.path.join(d, f), 'wt', encoding='utf8') as fd:
                    fd.write('x\n')
            os.symlink('libapp.so.1', os.path.join(d, 'opt/x/lib/libapp.so'))
            os.symlink('app', os.path.join(d, 'opt/x/include/app2'))

            if not item._selectFiles(None, d):
                return None
            ret = []
            for dirPath, dirs, files in os.walk(d):
                ret += [os.path.relpath(os.path.join(dirPath, f), d) for f in files]
                ret += [os.path.relpath(os.path.join(dirPath, x), d) + '/' for x in dirs]
            return sorted(ret)

    def testSelectFiles(self):
        everything = ['etc/', 'etc/app.conf', 'opt/', 'opt/x/', 'opt/x/bin/', 'opt/x/bin/app', 'opt/x/bin/app-gui',
                      'opt/x/include/', 'opt/x/include/app/', 'opt/x/include/app/app.h', 'opt/x/include/app2/',
                      'opt/x/lib/', 'opt/x/lib/libapp.so', 'opt/x/lib/libapp.so.1']
        self.assertEqual(self._selectFiles(), everything)

        # the directories left empty are removed
        self.assertEqual(self._selectFiles(files=['{prefix}/bin/app-*', '{prefix}/include']),
                         ['opt/', 'opt/x/', 'opt/x/bin/', 'opt/x/bin/app-gui', 'opt/x/include/',
                          'opt/x/include/app/', 'opt/x/include/app/app.h', 'opt/x/include/app2/'])

        # the rest of the same artifact
        self.assertEqual(self._selectFiles(excludeFiles=['{prefix}/bin/app-*', '{prefix}/include']),
                         ['etc/', 'etc/app.conf', 'opt/', 'opt/x/', 'opt/x/bin/', 'opt/x/bin/app', 'opt/x/lib/',
                          'opt/x/lib/libapp.so', 'opt/x/lib/libapp.so.1'])

        self.assertEqual(self._selectFiles(files=['{prefix}/lib'], excludeFiles=['{prefix}/lib/*.so']),
                         ['opt/', 'opt/x/', 'opt/x/lib/', 'opt/x/lib/libapp.so.1'])

        # a pattern matching nothing is only a warning, a package without file an error
        self.assertEqual(self._selectFiles(files=['{prefix}/bin/app', '{prefix}/bin/nothing']),
                         ['opt/', 'opt/x/', 'opt/x/bin/', 'opt/x/bin/app'])
        self.assertIsNone(self._selectFiles(files=['{prefix}/nothing']))
        self.assertIsNone(self._selectFiles(files=['{prefix}/bin'], excludeFiles=['{prefix}/bin/app*']))

    def testDebianDir(self):
        item = self._artifact(description='summary\nlonger', depends={'Ubuntu': ['xkb-data']},
                              scripts={'postinst': 'echo hi'}, controlFields={'Homepage': 'https://example.com'})
        item.machine.prefix = '/opt/x'
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'etc'))
            os.makedirs(os.path.join(d, 'opt', 'x', 'etc'))
            for f in ('etc/a.conf', 'opt/x/etc/b.conf'):
                with open(os.path.join(d, f), 'wt', encoding='utf8') as fd:
                    fd.write('x\n')

            item._writeDebianDir(d, ['libc6 (>= 2.34)', 'xkb-data'], [])
            with open(os.path.join(d, 'DEBIAN', 'control'), 'rt', encoding='utf8') as f:
                control = f.read()
            self.assertIn('Package: pkg\nVersion: 1.0-1~ubuntu24.04\nArchitecture: amd64\n', control)
            self.assertIn('Depends: libc6 (>= 2.34), xkb-data\n', control)
            self.assertIn('Homepage: https://example.com\n', control)
            self.assertTrue(control.endswith('Description: summary\n longer\n'))

            with open(os.path.join(d, 'DEBIAN', 'conffiles'), 'rt', encoding='utf8') as f:
                self.assertEqual(f.read(), '/etc/a.conf\n/opt/x/etc/b.conf\n')

            with open(os.path.join(d, 'DEBIAN', 'postinst'), 'rt', encoding='utf8') as f:
                self.assertEqual(f.read(), '#!/bin/sh\nset -e\necho hi\n')
            self.assertTrue(os.access(os.path.join(d, 'DEBIAN', 'postinst'), os.X_OK))
            # not in the directories of the dynamic linker
            self.assertFalse(os.path.exists(os.path.join(d, 'DEBIAN', 'triggers')))

    def testLdconfigTrigger(self):
        item = self._artifact()
        item.machine.prefix = '/usr'
        with tempfile.TemporaryDirectory() as d:
            item._writeDebianDir(d, [], [os.path.join(d, 'usr/lib/libfoo.so.1')])
            with open(os.path.join(d, 'DEBIAN', 'triggers'), 'rt', encoding='utf8') as f:
                self.assertEqual(f.read(), 'activate-noawait ldconfig\n')

    def testPermissions(self):
        with tempfile.TemporaryDirectory() as d:
            sub = os.path.join(d, 'opt', 'x')
            os.makedirs(sub)
            os.chmod(sub, 0o775)
            f = os.path.join(sub, 'f')
            with open(f, 'wt', encoding='utf8') as fd:
                fd.write('x')
            os.chmod(f, 0o775)
            PackageArtifact._fixPermissions(d)
            self.assertEqual(os.stat(sub).st_mode & 0o7777, 0o755)
            self.assertEqual(os.stat(f).st_mode & 0o7777, 0o755)


class TestRpmPackageArtifact(unittest.TestCase):

    def _artifact(self, distribVersion='45', **kwargs):
        kwargs.setdefault('version', '1.0')
        kwargs.setdefault('maintainer', 'Me <me@example.com>')
        item = PackageArtifact('pkg', ['a'], **kwargs)
        item.machine = Machine('Fedora', distribVersion, 'Fedora', 'x86_64', 'x86_64')
        item.machine.prefix = '/opt/x'
        return item

    def testSettings(self):
        self.assertTrue(self._artifact()._checkSettings())
        self.assertEqual(self._artifact()._packageFormat(), 'rpm')
        self.assertIn('rpm-build', self._artifact().pkgs['Fedora'])
        self.assertEqual(self._artifact().rpmVersion(), '1.0-1.fc45')
        self.assertEqual(self._artifact().packageVersion(), '1.0-1.fc45')
        self.assertEqual(self._artifact(distribSuffix=False, revision='2').rpmVersion(), '1.0-2')
        self.assertEqual(self._artifact()._packageFileName(), 'pkg-1.0-1.fc45.x86_64.rpm')
        self.assertEqual(self._artifact(version='3:1.0')._packageFileName(), 'pkg-1.0-1.fc45.x86_64.rpm')
        # rpm package names can have upper case letters and _
        self.assertTrue(self._artifact(packageName='My_Pkg')._checkSettings())
        self.assertTrue(self._artifact(scripts={'post': 'x', 'postinst': 'y'})._checkSettings())

        self.assertFalse(self._artifact(version='1.0-2')._checkSettings())
        self.assertFalse(self._artifact(revision='1-2')._checkSettings())
        self.assertFalse(self._artifact(version='x:1.0')._checkSettings())
        self.assertFalse(self._artifact(packageFormat='deb')._checkSettings())

    def testScripts(self):
        item = self._artifact(scripts={'postinst': 'a', 'post': 'b', 'prerm': 'c', 'pretrans': 'd'})
        # the rpm scriptlet wins over the Debian script
        self.assertEqual(item._rpmScripts(), {'post': 'b', 'preun': 'c', 'pretrans': 'd'})

    def testSpec(self):
        item = self._artifact(version='2:1.0', description='summary 100%\nlonger', packageLicense='MIT',
                              depends={'Fedora': ['other = {version}']}, controlFields={'Homepage': 'https://x.org'},
                              rpmFields={'Conflicts': 'oldpkg'},
                              scripts={'postinst': 'echo hi', 'postun': '#!/usr/bin/python3\nprint(1)'})
        with tempfile.TemporaryDirectory() as d:
            for f in ('opt/x/bin/prog', 'opt/x/etc/x.conf', 'etc/x/y.conf', 'opt/x/lib64/libx.so.1'):
                os.makedirs(os.path.dirname(os.path.join(d, f)), exist_ok=True)
                with open(os.path.join(d, f), 'wt', encoding='utf8') as fd:
                    fd.write('x\n')
            os.symlink('libx.so.1', os.path.join(d, 'opt/x/lib64/libx.so'))

            systemDirs = {'/opt': ['filesystem'], '/etc': ['filesystem'], '/opt/x': ['pkg']}
            spec = item._rpmSpec(d, lambda p: systemDirs.get(p, []))

            self.assertIn('Name: pkg\nEpoch: 2\nVersion: 1.0\nRelease: 1.fc45\nSummary: summary 100%%\n', spec)
            self.assertIn('License: MIT\nPackager: Me <me@example.com>\n', spec)
            self.assertIn('Conflicts: oldpkg\nURL: https://x.org\nRequires: other = 2:1.0-1.fc45\n', spec)
            self.assertIn('%description\nlonger\n', spec)
            self.assertIn(f"cp -a {d}/. %{{buildroot}}/", spec)

            files = spec[spec.index('%files'):].split('\n\n')[0].splitlines()
            # /opt/x was owned by an older version of the package
            self.assertEqual(files, [
                '%files', '%defattr(-,root,root,-)',
                '%dir /etc/x', '%dir /opt/x', '%dir /opt/x/bin', '%dir /opt/x/etc', '%dir /opt/x/lib64',
                '%config(noreplace) /etc/x/y.conf',
                '/opt/x/bin/prog',
                '%config(noreplace) /opt/x/etc/x.conf',
                '/opt/x/lib64/libx.so',
                '/opt/x/lib64/libx.so.1',
            ])
            self.assertIn('\n%post\necho hi\n', spec)
            self.assertIn('\n%postun -p /usr/bin/python3\nprint(1)\n', spec)
