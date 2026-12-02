from typing import override

from prompts import system as system_prompts
from core import chat_endpoint
from core.agent import AgentConfig, build_agent_graph
from core.config import get_language
from pipeline.base import BasePipeline
from pipeline.peach_steps import (
    CompilationStep,
    DatamodelGenerationSteps,
    DatamodelValidationSteps,
    MutatorSteps,
    ProtocolDiscoverySteps,
)


class PeachPipeline(
    ProtocolDiscoverySteps,
    DatamodelGenerationSteps,
    DatamodelValidationSteps,
    MutatorSteps,
    CompilationStep,
    BasePipeline,
):
    def __init__(self):
        endpoint = chat_endpoint.worker_chat_endpoint
        if endpoint is None:
            raise RuntimeError('Select a model configured through the model API before starting generation')
        super().__init__()
        state_changed = False
        if self.state.get("peach_step_layout") not in {
            "combined-dsl-plan-v2", "combined-dsl-mutators-v3",
        }:
            previous_index = self.state.get("current_step_index", 0)
            if previous_index >= 2:
                self.state["current_step_index"] = previous_index - 1
            elif previous_index >= 1:
                self.state["current_step_index"] = 1
            self.state["peach_step_layout"] = "combined-dsl-plan-v2"
            state_changed = True
        if self.state.get("peach_step_layout") != "combined-dsl-mutators-v3":
            # Old runs can point into removed steps or beyond the new step list.
            # Resume these runs at final compilation with the retained sources.
            self.state["current_step_index"] = min(self.state.get("current_step_index", 0), 5)
            self.state["peach_step_layout"] = "combined-dsl-mutators-v3"
            state_changed = True
        if (
            self.state.get("current_step_index", 0) >= 2
            and (
                self.state.get("datamodel_format") != "peach-dsl-v1"
                or "unsupported_types"
                not in self.state.get("data_type_analysis", {})
            )
        ):
            # Runs created before combined planning must regenerate their editable
            # DSL and prefixed ExtendedType contract before validation or codegen.
            self.state["current_step_index"] = 1
            state_changed = True
        if state_changed:
            self.save_state()
        peach_model = endpoint.model
        self.agent_config = AgentConfig(
            language=get_language(),
            temperature=0.7,
            model=peach_model,
            system_prompt=system_prompts.peach(),
        )
        self.agent_graph = build_agent_graph(
            retriever=self.retriever, config=self.agent_config
        )
        self.diagnosis_agent_config = AgentConfig(
            language=get_language(),
            temperature=0.0,
            model=peach_model,
            system_prompt=system_prompts.datamodel_diagnosis(),
        )
        self.datamodel_autofix_agent_config = AgentConfig(
            language=get_language(),
            temperature=self.agent_config.temperature,
            model=peach_model,
            system_prompt=system_prompts.datamodel_repair(),
        )

    @override
    def steps(self):
        steps = [
            ("Step 1: Packet Types Extraction", self.step_1_packet_types_extraction),
            ("Step 2: Datamodel Generation", self.step_2_datamodel_generation),
            (
                "Step 3: Datamodel Validation & Fix",
                self.step_3_datamodel_validation_and_fix,
            ),
            ("Step 4: Mutator Generation", self.step_4_mutator_generation),
            ("Step 5: Mutator Validation & Fix", self.step_5_mutator_validation_and_fix),
        ]

        steps.append(
            ("Final Compilation", self.step_final_compile),
        )

        return steps
