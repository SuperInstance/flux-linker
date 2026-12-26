"""Tests for the FLUX linker - combining bytecode modules into one program."""
import importlib.util
import os

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(module_name, filename):
    """Load a sibling module by path so the test works under any import mode."""
    path = os.path.join(REPO_ROOT, filename)
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


linker = _load("flux_linker", "linker.py")


class TestModule:
    def test_size_is_the_bytecode_length(self):
        m = linker.Module(name="test", bytecode=[0x18, 0, 42, 0x00])
        assert m.size() == 4

    def test_add_symbol_records_type_and_module(self):
        m = linker.Module(name="test", bytecode=[0x00])
        m.add_symbol("main", linker.SymbolType.LABEL, 0)
        sym = m.symbols["main"]
        assert sym.symbol_type == linker.SymbolType.LABEL
        assert sym.module == "test"
        assert sym.resolved is False

    def test_exports_and_imports_are_tracked(self):
        m = linker.Module(name="test", bytecode=[0x00])
        m.add_export("main")
        m.add_import("math_lib")
        assert m.exports == ["main"]
        assert m.imports == ["math_lib"]

    def test_new_module_has_no_symbols_or_relocations(self):
        m = linker.Module(name="test", bytecode=[0x00])
        assert m.symbols == {}
        assert m.relocations == []


class TestLinkBasics:
    def test_linking_nothing_produces_an_empty_result(self):
        result = linker.FluxLinker().link()
        assert result.modules_linked == 0
        assert result.bytecode == []
        assert result.errors == []

    def test_single_module_is_copied_verbatim(self):
        lk = linker.FluxLinker()
        lk.add_module(linker.Module(name="main", bytecode=[0x18, 0, 42, 0x00]))
        result = lk.link()
        assert result.modules_linked == 1
        assert result.bytecode == [0x18, 0, 42, 0x00]

    def test_two_modules_are_concatenated(self):
        lk = linker.FluxLinker()
        lk.add_module(linker.Module(name="a", bytecode=[0x18, 0, 10, 0x18]))
        lk.add_module(linker.Module(name="b", bytecode=[0x18, 1, 20, 0x00]))
        result = lk.link()
        assert result.modules_linked == 2
        assert result.bytecode == [0x18, 0, 10, 0x18, 0x18, 1, 20, 0x00]

    def test_link_two_links_exactly_two_modules(self):
        a = linker.Module(name="a", bytecode=[0x00])
        b = linker.Module(name="b", bytecode=[0x00])
        result = linker.FluxLinker().link_two(a, b)
        assert result.modules_linked == 2
        assert len(result.bytecode) == 2


class TestSymbolOffsets:
    def test_offsets_are_shifted_by_the_preceding_modules(self):
        lk = linker.FluxLinker()
        mod_a = linker.Module(name="a", bytecode=[0x18, 0, 42, 0x00])
        mod_a.add_symbol("main", linker.SymbolType.LABEL, 0)
        mod_b = linker.Module(name="b", bytecode=[0x18, 1, 7, 0x00])
        mod_b.add_symbol("helper", linker.SymbolType.LABEL, 0)
        lk.add_module(mod_a)
        lk.add_module(mod_b)
        result = lk.link()
        assert result.symbols["main"].offset == 0
        assert result.symbols["helper"].offset == 4

    def test_intra_module_offsets_are_preserved(self):
        lk = linker.FluxLinker()
        mod_a = linker.Module(name="a", bytecode=[0x00] * 8)
        mod_a.add_symbol("mid", linker.SymbolType.LABEL, 3)
        lk.add_module(mod_a)
        result = lk.link()
        assert result.symbols["mid"].offset == 3


class TestRelocations:
    def _module_with_reloc(self, name, bytecode, symbol_name, offset):
        mod = linker.Module(name=name, bytecode=bytecode)
        mod.relocations.append(
            linker.Relocation(offset=offset, symbol_name=symbol_name, module=name)
        )
        return mod

    def test_resolved_relocation_patches_the_target_offset(self):
        lk = linker.FluxLinker()
        mod_a = linker.Module(name="a", bytecode=[0x18, 0, 42, 0x00])
        mod_a.add_symbol("main", linker.SymbolType.LABEL, 2)
        mod_b = self._module_with_reloc("b", [0xFF, 0xFF, 0xFF, 0x00], "main", 0)
        lk.add_module(mod_a)
        lk.add_module(mod_b)
        result = lk.link()
        assert result.relocations_resolved == 1
        assert result.errors == []
        assert result.bytecode[4] == 2
        assert result.bytecode[5] == 0

    def test_unresolved_relocation_is_reported_as_an_error(self):
        lk = linker.FluxLinker()
        lk.add_module(self._module_with_reloc("b", [0xFF, 0xFF, 0xFF, 0x00], "missing", 0))
        result = lk.link()
        assert result.relocations_resolved == 0
        assert result.errors == ["Unresolved symbol: missing"]


class TestLibraries:
    def test_imported_library_bytecode_is_appended(self):
        lk = linker.FluxLinker()
        lk.add_library("math", [0x22, 1, 1, 0, 0x00])
        mod = linker.Module(name="main", bytecode=[0x18, 0, 5, 0x18, 1, 1])
        mod.add_import("math")
        lk.add_module(mod)
        result = lk.link()
        assert len(result.bytecode) == 6 + 5
        assert result.bytecode[6:] == [0x22, 1, 1, 0, 0x00]

    def test_imported_library_gets_a_symbol_at_the_appended_offset(self):
        lk = linker.FluxLinker()
        lk.add_library("math", [0x22, 1, 1, 0, 0x00])
        mod = linker.Module(name="main", bytecode=[0x18, 0, 5, 0x18, 1, 1])
        mod.add_import("math")
        lk.add_module(mod)
        result = lk.link()
        assert result.symbols["math"].offset == 6

    def test_unknown_import_is_not_an_error(self):
        lk = linker.FluxLinker()
        mod = linker.Module(name="main", bytecode=[0x00])
        mod.add_import("not_installed")
        lk.add_module(mod)
        result = lk.link()
        assert result.errors == []
        assert len(result.bytecode) == 1


class TestSymbol:
    def test_symbol_defaults_to_unresolved(self):
        s = linker.Symbol(name="main", symbol_type=linker.SymbolType.LABEL,
                          offset=0, module="test")
        assert s.resolved is False
        assert s.size == 0

    def test_every_symbol_type_is_available(self):
        assert {t.value for t in linker.SymbolType} == {
            "label", "function", "variable", "external",
        }
