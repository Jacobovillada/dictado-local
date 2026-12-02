/* Ejecutable de «Dictado Local.app». macOS exige que el ejecutable de una app sea un binario,
 * no un script: este solo busca Resources/lanzador.sh dentro de la misma app y lo corre.
 * Viene compilado (universal: Apple y Intel) para que nadie necesite las herramientas de
 * desarrollo de Apple. Para recompilarlo:
 *   cc -O2 -arch arm64 -arch x86_64 -mmacosx-version-min=11.0 -o mac/lanzador mac/lanzador.c */
#include <limits.h>
#include <libgen.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

int main(void) {
    char ruta[PATH_MAX], real[PATH_MAX], script[PATH_MAX];
    uint32_t n = sizeof(ruta);
    if (_NSGetExecutablePath(ruta, &n) != 0 || !realpath(ruta, real)) return 1;
    /* .../Dictado Local.app/Contents/MacOS/dictado → .../Contents/Resources/lanzador.sh */
    snprintf(script, sizeof(script), "%s/../Resources/lanzador.sh", dirname(real));
    execl("/bin/bash", "bash", script, (char *)0);
    return 1;
}
