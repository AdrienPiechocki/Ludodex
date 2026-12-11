// LudodexLog template for Java (Minecraft mods, libGDX games, any JVM program).
// Call:   LudodexLog.event("BOSS DEFEATED", "name=Dragon");
// The log is ludodex.log in the working directory unless -Dludodex.log=/path/to/file is given.
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardOpenOption;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;

public final class LudodexLog {
    private static final DateTimeFormatter STAMP = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");
    private static final Path PATH = Paths.get(System.getProperty("ludodex.log", "ludodex.log"));
    private static final Object LOCK = new Object();

    static { event("SESSION START", "logger=1.0"); }

    private LudodexLog() {}

    /** "[2026-03-04 21:05:09] KEY | a=1 | b=two" */
    public static String format(LocalDateTime now, String key, String... details) {
        StringBuilder sb = new StringBuilder("[").append(STAMP.format(now)).append("] ").append(key);
        for (String d : details) sb.append(" | ").append(d);
        return sb.toString();
    }

    public static void event(String key, String... details) {
        String line = format(LocalDateTime.now(), key, details) + "\n";
        synchronized (LOCK) {
            try {
                // CREATE + APPEND: never truncates; each call reopens the file, so it is flushed at once
                Files.write(PATH, line.getBytes(StandardCharsets.UTF_8),
                        StandardOpenOption.CREATE, StandardOpenOption.APPEND);
            } catch (IOException e) { /* a missing log must never crash the game */ }
        }
    }
}
