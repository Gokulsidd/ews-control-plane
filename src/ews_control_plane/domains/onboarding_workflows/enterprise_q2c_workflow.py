"""Temporal Durable EnterpriseQ2CWorkflow with parallel gate signals & SLA timers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta


@dataclass
class EnterpriseQ2CInput:
    deal_id: str
    quote_id: str
    required_gate_ids: list[str]
    sla_warn_hours: int = 24
    sla_escalate_hours: int = 48


@dataclass
class GateSignalPayload:
    gate_id: str
    decision: str  # Approved | Waived | ChangesRequested | Rejected
    actor_email: str


@dataclass
class EnterpriseQ2CResult:
    deal_id: str
    quote_id: str
    outcome: str  # IssuedToBuyer | ChangesRequested | Rejected
    escalated_gates: list[str] = field(default_factory=list)


def build_enterprise_q2c_workflow_class():  # type: ignore[no-untyped-def]
    """Construct the Temporal @workflow.defn class lazily when temporalio is installed."""
    import asyncio

    from temporalio import workflow  # type: ignore[import-not-found]

    @workflow.defn(name="EnterpriseQ2CWorkflow")
    class EnterpriseQ2CWorkflow:
        def __init__(self) -> None:
            self._decisions: dict[str, GateSignalPayload] = {}

        @workflow.signal(name="gate_decision")
        def on_gate_decision(self, sig: GateSignalPayload) -> None:
            self._decisions[sig.gate_id] = sig

        @workflow.run
        async def run(self, params: EnterpriseQ2CInput) -> EnterpriseQ2CResult:
            escalated: list[str] = []

            async def _wait_single_gate(gate_id: str) -> str:
                try:
                    await workflow.wait_condition(
                        lambda: gate_id in self._decisions,
                        timeout=timedelta(hours=params.sla_escalate_hours),
                    )
                except TimeoutError:
                    escalated.append(gate_id)
                    await workflow.wait_condition(lambda: gate_id in self._decisions)
                return self._decisions[gate_id].decision

            # Parallel fan-out across Compliance, Finance, and Tech Readiness gates!
            results = await asyncio.gather(
                *[_wait_single_gate(gid) for gid in params.required_gate_ids]
            )

            if "Rejected" in results:
                outcome = "Rejected"
            elif "ChangesRequested" in results:
                outcome = "ChangesRequested"
            else:
                outcome = "IssuedToBuyer"

            return EnterpriseQ2CResult(
                deal_id=params.deal_id,
                quote_id=params.quote_id,
                outcome=outcome,
                escalated_gates=escalated,
            )

    return EnterpriseQ2CWorkflow
