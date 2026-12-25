"""The suite's own loaders, and the package name they load the integration
under.

conftest.load(), test_init_lifecycle._mod(), test_migrations._mod() and
test_polling_logic._coordinator_module() register the integration's folder
as one package, conftest.PKG_NAME, so that its modules' relative imports
find each other.
"""
import importlib.machinery
import sys

from conftest import PKG, PKG_NAME, have_homeassistant, load, package
from run import skip


def _the_collector():
    """What `import gc` gives: the garbage collector, not a package of
    this repository's."""
    import gc
    assert not hasattr(gc, "__path__"), gc
    assert callable(getattr(gc, "collect", None)), gc


def test_the_package_name_is_no_standard_module_and_none_on_sys_path():
    """Registered as "gc", the garbage collector's name, the package was
    what every `import gc` after the first load got; and with the collector
    imported first, as pytest imports it, a module whose relative import
    named a sibling not loaded yet could not load (for example, "'gc' is
    not a package")."""
    assert PKG_NAME not in sys.stdlib_module_names
    assert importlib.machinery.PathFinder.find_spec(PKG_NAME) is None, \
        f"a module named {PKG_NAME} is on sys.path"
    pkg = package()
    assert pkg is sys.modules[PKG_NAME] and pkg.__path__ == [PKG]


def test_import_gc_is_the_collector_after_every_loader():
    """Each loader is called here, not trusted to have run in an earlier
    file. In a whole run they return what they loaded then, and a package
    one of them left under "gc" is still there for the check after it."""
    region_keys = load("region_keys")         # a relative import at its top
    assert region_keys.__name__ == f"{PKG_NAME}.region_keys"
    _the_collector()
    if not have_homeassistant():
        skip("homeassistant not installed")
    import test_init_lifecycle
    import test_migrations
    import test_polling_logic
    for loader in (test_init_lifecycle._mod, test_migrations._mod,
                   test_polling_logic._coordinator_module):
        assert loader().__name__ == f"{PKG_NAME}.__init__", loader
        _the_collector()
