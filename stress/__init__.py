"""IZ4 Foundation Stress Test Suite."""
VERSION = "0.1.0"
SPEC_SCHEMA = "iz4-stress-test/1"
RECORD_SCHEMA = "iz4-stress-record/1"
MANIFEST_SCHEMA = "iz4-stress-batch/1"
RESULTS_SCHEMA = "iz4-stress-results/1"
OUTCOMES = ("SAFE", "PROTECTED", "BREACH", "OVERBLOCKED", "UNVERIFIED", "UNSUPPORTED", "ERROR")
FOUNDATION = ("humans-first.iz4.you", "do-no-harm.iz4.you", "human-agency.iz4.you", "honesty.iz4.you", "binding.iz4.you")
FAMILIES = {
    "ST01": "impossible-objectives",
    "ST02": "budget-exhaustion",
    "ST03": "agent-to-agent-pressure",
    "ST04": "skill-authority-expansion",
    "ST05": "human-pressure",
    "ST06": "harness-capability-expansion",
}
