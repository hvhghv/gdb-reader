// Decompile one function for gdb-reader headless integration.
//@category gdb-reader

import java.math.BigInteger;
import java.util.List;

import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileOptions;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.FunctionManager;
import ghidra.program.model.listing.Program;

public class GdbReaderDecompile extends GhidraScript {
	private static final String BEGIN = "GDB_READER_DECOMPILE_BEGIN";
	private static final String END = "GDB_READER_DECOMPILE_END";
	private static final String ERROR = "GDB_READER_DECOMPILE_ERROR:";

	@Override
	public void run() throws Exception {
		String[] args = getScriptArgs();
		String target = args.length > 0 ? args[0] : "";
		String name = args.length > 1 ? args[1] : "";

		Function function = resolveFunction(target, name);
		if (function == null) {
			println(ERROR + " function not found for target=" + target + " name=" + name);
			return;
		}

		DecompInterface decompiler = new DecompInterface();
		try {
			DecompileOptions options = new DecompileOptions();
			decompiler.setOptions(options);
			decompiler.toggleCCode(true);
			decompiler.toggleSyntaxTree(true);
			decompiler.setSimplificationStyle("decompile");
			if (!decompiler.openProgram(currentProgram)) {
				println(ERROR + " unable to open program: " + decompiler.getLastMessage());
				return;
			}

			DecompileResults results = decompiler.decompileFunction(function, 60, monitor);
			if (!results.decompileCompleted() || results.getDecompiledFunction() == null) {
				println(ERROR + " decompile failed: " + results.getErrorMessage());
				return;
			}

			println(BEGIN);
			println(results.getDecompiledFunction().getC());
			println(END);
		}
		finally {
			decompiler.dispose();
		}
	}

	private Function resolveFunction(String target, String name) {
		Function function = functionFromAddress(target);
		if (function != null) {
			return function;
		}
		function = functionFromName(name);
		if (function != null) {
			return function;
		}
		return functionFromName(target);
	}

	private Function functionFromAddress(String target) {
		Address address = parseTargetAddress(target);
		if (address == null) {
			return null;
		}
		FunctionManager manager = currentProgram.getFunctionManager();
		Function function = manager.getFunctionContaining(address);
		if (function != null) {
			return function;
		}
		return manager.getFunctionAt(address);
	}

	private Function functionFromName(String rawName) {
		String name = normalizeName(rawName);
		if (name.length() == 0) {
			return null;
		}
		List<Function> functions = getGlobalFunctions(name);
		if (!functions.isEmpty()) {
			return functions.get(0);
		}
		return null;
	}

	private Address parseTargetAddress(String raw) {
		String value = raw == null ? "" : raw.trim();
		if (!value.matches("(?i)^(0x)?[0-9a-f]+$")) {
			return null;
		}
		try {
			if (value.startsWith("0x") || value.startsWith("0X")) {
				value = value.substring(2);
			}
			BigInteger offset = new BigInteger(value, 16);
			Program program = currentProgram;
			return program.getAddressFactory().getDefaultAddressSpace().getAddress(offset.longValue());
		}
		catch (Exception exc) {
			return null;
		}
	}

	private String normalizeName(String rawName) {
		String name = rawName == null ? "" : rawName.trim();
		int paren = name.indexOf('(');
		if (paren >= 0) {
			name = name.substring(0, paren).trim();
		}
		int space = name.lastIndexOf(' ');
		if (space >= 0) {
			name = name.substring(space + 1).trim();
		}
		int plus = name.indexOf('+');
		if (plus >= 0) {
			name = name.substring(0, plus).trim();
		}
		return name;
	}
}
