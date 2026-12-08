#include <stdio.h>
#include <hello.h>

int main(void)
{
	printf("meson, zlib %s\n", hello_zlib_version());
	return 0;
}
