package com.ft.perftest;

/** Versioned, credential-free business plan shared by SDK-off and SDK-on runs. */
final class BrowsingWorkload implements LoadScheduler.Schedule {
    static final String ID = "android-native-browsing-v4";
    static final String SCHEDULER = "fixed_plan_skip_expired_slots_250ms_cap_v1";
    static final int LOG = 1, ACTION = 2, HTTP = 4, IMAGE = 8, VIEW = 16, SCROLL = 32, ERROR = 64;
    static final int RESPONSE_BYTES = 4096, IMAGE_BYTES = 16384, LOG_BYTES = 256;
    private static final int[] TIMES = {0, 1, 2, 3, 4, 5, 6, 8, 10, 12, 13, 15, 16, 18, 20, 22, 25, 26, 27, 28, 29, 30, 32, 35, 38, 40, 42, 45, 48, 52};
    private static final int[] LOG_TIMES = {0, 2, 4, 5, 6, 8, 10, 12, 13, 16, 18, 22, 25, 27, 29, 30, 32, 35, 38, 42, 45, 48, 52};
    private static final int[] ACTION_TIMES = {4, 8, 12, 16, 18, 22, 25, 32, 35, 38, 42, 45, 52};
    private static final int[] VIEW_TIMES = {0, 25, 45};
    private static final int[] SCROLL_TIMES = {6, 10, 13, 15, 20, 29, 40, 48};
    final int seconds, rate;
    final boolean medium;
    final boolean mixedErrors;

    BrowsingWorkload(int seconds, boolean medium, int rate) {
        this(seconds, medium, rate, false);
    }

    BrowsingWorkload(int seconds, boolean medium, int rate, boolean mixedErrors) {
        if (seconds < 0 || medium && rate < 2) throw new IllegalArgumentException("Invalid browsing plan");
        this.seconds = seconds; this.medium = medium; this.rate = rate;
        this.mixedErrors = mixedErrors;
    }

    String identity() { return mixedErrors ? "android-native-browsing-v5" : ID; }

    static final class Step {
        final int flags, cycle, second;
        final String page;
        final boolean businessAction;
        Step(int flags, int cycle, int second, boolean businessAction) {
            this.flags = flags; this.cycle = cycle; this.second = second;
            this.businessAction = businessAction;
            this.page = second >= 25 && second < 45 ? "detail" : "list";
        }
        boolean has(int flag) { return (flags & flag) != 0; }
        boolean ui() { return has(VIEW | SCROLL) || businessAction; }
    }

    @Override public int size() {
        if (medium) return seconds * rate;
        int count = seconds / 60 * TIMES.length;
        for (int time : TIMES) if (time < seconds % 60) count++;
        return count;
    }

    @Override public long offsetNanos(int index) {
        return medium ? Math.round(index * 1e9 / rate)
                : (index / TIMES.length * 60L + TIMES[index % TIMES.length]) * 1_000_000_000L;
    }

    Step step(int index) {
        int elapsed = medium ? index / rate : index / TIMES.length * 60 + TIMES[index % TIMES.length];
        int second = elapsed % 60;
        boolean scheduled = !medium || index % rate == 0;
        // Every scheduled sample performs one request; images replace ordinary bodies.
        int flags = HTTP | (medium ? LOG | ACTION : 0);
        if (scheduled) {
            if (contains(LOG_TIMES, second)) flags |= LOG;
            if (contains(ACTION_TIMES, second)) flags |= ACTION;
            if (second == 3 || second == 28) flags |= IMAGE;
            if (contains(VIEW_TIMES, second)) flags |= VIEW;
            if (contains(SCROLL_TIMES, second)) flags |= SCROLL;
        }
        boolean businessAction = scheduled && contains(ACTION_TIMES, second);
        // Replace synthetic actions only, with at most one error per 100 mixed samples.
        if (medium && mixedErrors && (index + 1) % 100 == 0 && !businessAction)
            flags = (flags & ~ACTION) | ERROR;
        return new Step(flags, elapsed / 60, second, businessAction);
    }

    int planned(int flag) {
        int count = 0;
        for (int i = 0; i < size(); i++) if (step(i).has(flag)) count++;
        return count;
    }

    private static boolean contains(int[] times, int second) {
        for (int time : times) if (time == second) return true;
        return false;
    }

    static String logMessage(int index) {
        StringBuilder result = new StringBuilder("Browsing event " + index + " ");
        while (result.length() < LOG_BYTES) result.append('x');
        return result.substring(0, LOG_BYTES);
    }
}
