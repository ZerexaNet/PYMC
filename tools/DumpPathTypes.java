// Prints WalkNodeEvaluator.getPathTypeFromState of every 1.21.1 block state, in state id order, as one line of
// comma-separated PathType ordinals. Used by tools/gen_path_types.py, which adds what depends on tags (fences, walls,
// trapdoors, fire, water, lava): without a data pack every tag is empty here.
//
// Run it from the folder of an unpacked 1.21.1 server (so the libraries are there):
//   java -cp "server-1.21.1.jar:libraries/..." tools/DumpPathTypes.java > types.txt
// The names are the obfuscated 1.21.1 ones (server.txt mappings):
//   ab = SharedConstants (tryDetectVersion a), akt = Bootstrap (bootStrap a),
//   dfy = Block (BLOCK_STATE_REGISTRY q), js = IdMapper (byId a, size c),
//   eqa = WalkNodeEvaluator (getPathTypeFromState b), dcc = BlockGetter, jd = BlockPos (ZERO c).
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;

public class DumpPathTypes {
    static Object state;

    public static void main(String[] args) throws Throwable {
        Class.forName("ab").getMethod("a").invoke(null);
        Class.forName("akt").getMethod("a").invoke(null);
        Object registry = Class.forName("dfy").getField("q").get(null);
        Method size = registry.getClass().getMethod("c");
        Method byId = registry.getClass().getMethod("a", int.class);
        Class<?> getter = Class.forName("dcc"), pos = Class.forName("jd"), block = Class.forName("dtc");
        Method type = Class.forName("eqa").getDeclaredMethod("b", getter, pos);
        type.setAccessible(true);
        Object zero = pos.getField("c").get(null);
        Object world = Proxy.newProxyInstance(getter.getClassLoader(), new Class<?>[]{getter}, (self, method, a) -> {
            if (method.getReturnType() == block) return state;
            throw new UnsupportedOperationException(method.toString());
        });
        int n = (Integer) size.invoke(registry);
        StringBuilder out = new StringBuilder();
        for (int i = 0; i < n; i++) {
            state = byId.invoke(registry, i);
            out.append(i == 0 ? "" : ",").append(((Enum<?>) type.invoke(null, world, zero)).ordinal());
        }
        System.err.println(n + " states");
        System.out.println("TYPES " + out);
    }
}
