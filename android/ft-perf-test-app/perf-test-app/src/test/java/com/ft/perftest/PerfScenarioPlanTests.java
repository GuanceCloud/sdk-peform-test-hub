package com.ft.perftest;

import org.junit.Test;
import java.util.List;
import static org.junit.Assert.*;

public class PerfScenarioPlanTests {
    @Test public void singleScenariosReallyRunOnlyOneCase() {
        for (String scenario : new String[]{"baseline", "sdk_light", "sdk_medium"}) {
            List<PerfScenarioPlan.Case> plan = PerfScenarioPlan.create(scenario, 20, 80, 37, 3);
            assertEquals(1, plan.size());
            assertEquals(scenario, plan.get(0).scenario);
            assertEquals("baseline".equals(scenario) ? 37 : "sdk_light".equals(scenario) ? 20 : 80, plan.get(0).rate);
        }
    }

    @Test public void comparisonMatchesIOSOrderAndPairsBothLoadsForEveryRepeat() {
        for (int repetitions : new int[]{1, 3}) {
            List<PerfScenarioPlan.Case> plan = PerfScenarioPlan.create("compare", 25, 90, 37, repetitions);
            assertEquals(4 * repetitions, plan.size());
            for (int i = 0; i < 2 * repetitions; i++) {
                PerfScenarioPlan.Case baseline = plan.get(i), sdk = plan.get(i + 2 * repetitions);
                assertFalse(baseline.usesSdk()); assertTrue(sdk.usesSdk());
                assertEquals(baseline.rate, sdk.rate);
                assertEquals(baseline.repetition, sdk.repetition);
                assertEquals(baseline.id, sdk.baselineCaseId);
                assertEquals(i % 2 == 0 ? 25 : 90, baseline.rate);
            }
        }
    }

    @Test public void legacyStressKeepsThreeCasesWithoutInventingMediumPair() {
        List<PerfScenarioPlan.Case> plan = PerfScenarioPlan.create("stress", 20, 80, 37, 3);
        assertEquals(3, plan.size());
        assertEquals("baseline", plan.get(0).id);
        assertNull(plan.get(2).baselineCaseId);
    }

    @Test(expected = IllegalArgumentException.class)
    public void typoCannotExpandIntoAllTests() {
        PerfScenarioPlan.create("sdk_typo", 20, 80, 20, 1);
    }
}
