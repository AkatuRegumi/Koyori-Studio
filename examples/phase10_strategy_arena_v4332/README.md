# Phase 10 Strategy Arena

A normal Saved Blueprint v2 for generic Strategy Memory validation. It declares three approved strategy identities (`wait`, `farm`, `harvest`) as ordinary declarative Candidate rules. Strategy Memory may only change soft utility; the existing IntentArbiter still owns hard priority/deadline ordering. After a generic dispatch reaches a verified terminal receipt, `strategy.commit_candidate_dispatch_episode` attributes Candidate → arbitration revision → dispatch/result and stages one terminal CAS commit.

This example is dry-run by default and contains no strategy-specific Runtime op or executor.
