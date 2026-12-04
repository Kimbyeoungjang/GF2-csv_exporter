"""Frozen Widgets-only GUI exclusions. Reassess on any Qt or GUI change.

Keep Windows platform/style, standard image formats, SVG, network and TLS
plugins, and Korean/English Qt translation catalogs. This profile is not a dependency-closure or vulnerability proof.
"""

# Qt software OpenGL fallback is unused by our Widgets-only UI. Legacy
# image handlers are not needed by any supported input or bundled resource.
OMIT = frozenset({
    'pyside6/opengl32sw.dll',
    'pyside6/plugins/imageformats/qicns.dll',
    'pyside6/plugins/imageformats/qtga.dll',
    'pyside6/plugins/imageformats/qtiff.dll',
    'pyside6/plugins/imageformats/qwbmp.dll',
})


# Keep only the two supported locales for Qt's own UI catalogs. Application
# text and game reference data are independent of these files. Retain all
# en/ko catalog families (including Qt Help) to avoid breaking dependencies
# between umbrella catalogs and module catalogs.
TRANSLATIONS = 'pyside6/translations/'
KEEP_LOCALES = ('_en.qm', '_ko.qm')


def omitted(name):
    path = str(name).replace('\\', '/').casefold()
    if path.startswith('_internal/'):
        path = path[len('_internal/'):]
    if path in OMIT:
        return True
    if path.startswith(TRANSLATIONS) and path.endswith('.qm'):
        return not path.endswith(KEEP_LOCALES)
    return False


def filter_toc(entries):
    """Filter by destination path, not by source basename."""
    return [entry for entry in entries if not omitted(entry[0])]


def verify_runtime(paths):
    unexpected = sorted(name for name in paths if omitted(name))
    if unexpected:
        raise ValueError('Unexpected excluded Qt runtime: ' + ', '.join(unexpected))
