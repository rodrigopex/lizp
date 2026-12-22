# Shared repository inputs: the CLI, compiler modules, assembler and package
# tools and the ISA specification. Static rules obtain the additional prelude
# files from _bvm_lizpc_prelude; behavior rules do not read them. Set BVM_ROOT
# to the repository root before including.
file(GLOB BVM_LIZPC_FRONTEND_MODULES CONFIGURE_DEPENDS
    "${BVM_ROOT}/frontends/lizp/*.py")
set(BVM_LIZPC_DEPENDS
    "${BVM_ROOT}/tools/lizpc"
    "${BVM_ROOT}/tools/bvm_asm.py"
    "${BVM_ROOT}/tools/bvm_package.py"
    "${BVM_ROOT}/spec/isa-v0.json"
    ${BVM_LIZPC_FRONTEND_MODULES})
