package com.ft.perftest;

import java.util.ArrayList;
import java.util.List;

/** Workload selection independent of device type and SDK lifecycle. */
final class PerfScenarioPlan {
    static final class Case {
        final String id, scenario, baselineCaseId;
        final int rate, repetition;
        Case(String id, String scenario, int rate, int repetition, String baselineCaseId) {
            this.id = id; this.scenario = scenario; this.rate = rate;
            this.repetition = repetition; this.baselineCaseId = baselineCaseId;
        }
        boolean usesSdk() { return !"baseline".equals(scenario); }
    }

    static List<Case> create(String selection, int light, int medium, int baseline, int repetitions) {
        List<Case> cases = new ArrayList<>();
        if ("compare".equals(selection)) {
            // Collect every clean baseline before any SDK initialization, as on iOS.
            for (boolean sdk : new boolean[]{false, true}) {
                for (int repeat = 1; repeat <= repetitions; repeat++) {
                    for (String tier : new String[]{"light", "medium"}) {
                        int rate = "light".equals(tier) ? light : medium;
                        String base = "baseline-" + tier + "-r" + repeat;
                        String scenario = sdk ? "sdk_" + tier : "baseline";
                        cases.add(new Case(sdk ? scenario + "-r" + repeat : base, scenario, rate, repeat, sdk ? base : null));
                    }
                }
            }
        } else if ("baseline".equals(selection) || "sdk_light".equals(selection) || "sdk_medium".equals(selection)) {
            cases.add(new Case(selection, selection, "baseline".equals(selection) ? baseline : "sdk_light".equals(selection) ? light : medium, 1, null));
        } else if ("all".equals(selection) || "stress".equals(selection)) {
            cases.add(new Case("baseline", "baseline", light, 1, null));
            cases.add(new Case("sdk_light", "sdk_light", light, 1, "baseline"));
            // Legacy medium has no rate-matched baseline; do not invent a pairing.
            cases.add(new Case("sdk_medium", "sdk_medium", medium, 1, null));
        } else {
            throw new IllegalArgumentException("Unknown performance scenario: " + selection);
        }
        return cases;
    }
}
