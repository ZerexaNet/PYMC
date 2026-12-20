// Prints BlockState.isSolid() (the legacy "solid" flag) of every 1.21.1 block state, in
// state id order, as one line of 0/1 characters. Used by tools/gen_legacy_solid.py.
//
// Run it from the folder of an unpacked 1.21.1 server (so the libraries are there):
//   java -cp "server-1.21.1.jar:libraries/..." tools/DumpLegacySolid.java > solid.txt
// The names are the obfuscated 1.21.1 ones (server.txt mappings):
//   ab = SharedConstants (tryDetectVersion a), akt = Bootstrap (bootStrap a),
//   dfy = Block (BLOCK_STATE_REGISTRY q), js = IdMapper (byId a, size c),
//   dtb$a = BlockBehaviour$BlockStateBase (isSolid e).
import java.lang.reflect.Method;

public class DumpLegacySolid {
    public static void main(String[] args) throws Throwable {
        Class.forName("ab").getMethod("a").invoke(null);
        Class.forName("akt").getMethod("a").invoke(null);
        Object registry = Class.forName("dfy").getField("q").get(null);
        Method size = registry.getClass().getMethod("c");
        Method byId = registry.getClass().getMethod("a", int.class);
        Method isSolid = Class.forName("dtb$a").getMethod("e");
        int n = (Integer) size.invoke(registry);
        StringBuilder out = new StringBuilder(n);
        for (int i = 0; i < n; i++) out.append((Boolean) isSolid.invoke(byId.invoke(registry, i)) ? '1' : '0');
        System.err.println(n + " states");
        System.out.println("SOLID " + out);
    }
}
