project('accmeson', 'c')

# links with the library of the cmake artifact, found with pkg-config in the prefix
hello = dependency('hello')
executable('accmeson', 'main.c', dependencies: hello, install: true,
           install_rpath: get_option('prefix') / get_option('libdir'))
