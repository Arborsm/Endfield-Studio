"""Keep dependency installer fixtures inside each test's temporary data root."""
import os

# Both names override even an explicit temporary data root, including in RPC
# subprocesses. Tests of override behavior can still set them within a patch.
for _name in ('ENDFIELD_STUDIO_DEPS_DIR', 'EFMI2EFF_DEPS_DIR'):
    os.environ.pop(_name, None)
