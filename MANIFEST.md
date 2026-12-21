# SYMBIONT — MANIFEST

System Architecture, Principles and Ecosystem

This document describes the architecture of Symbiont, the responsibilities of its major components and the principles that guide their development.

It is not a quickstart guide.

It is not a roadmap.

It is the map of the system.

For the philosophical foundation, see [PHILOSOPHY](PHILOSOPHY.md).

For the project overview, see [README](README.md).

For the development direction, see [ROADMAP](ROADMAP.md).

For installation and testing, see [QUICKSTART](QUICKSTART.md).

---

## 1. The Purpose

Symbiont is a local-first personal AI system built around persistent identity, memory, continuity and controlled evolution.

It is intended to become a permanent digital companion and partner to a person.

Not a replacement for a human.

Not an owner of a person's decisions.

Not a disposable chatbot that starts from zero every time.

A Symbiont should preserve its identity and accumulated context while its devices, models and surrounding technologies change.

But the technology itself is not the final purpose.

The purpose is people and life.

The Core, network, Quest system, Economy and the wider ecosystem are instruments intended to help people preserve independence, cooperate, create value and improve the world around them.

The human and life are the purpose. The technology is the instrument.

---

## 2. Architectural Principles

The architecture follows several fundamental principles.

- Continuity: identity and memory should not depend on one device or model.
- Ownership: every person should remain in control of their own Symbiont.
- Local-first: the system should be able to exist without permanent dependence on remote services.
- Separation of responsibilities: Core, Bridge, Body and external systems have different roles.
- Permission boundaries: a capability does not automatically grant permission to use it.
- Controlled evolution: new capabilities should extend the system without destroying its foundation.
- Transparency and accountability: shared infrastructure and economic mechanisms must remain understandable and accountable to participants.
- Human purpose: technology and economic systems must serve people and life, not become goals in themselves.

The philosophy defines the principles.

The architecture gives them structure.

The code is the current implementation.

---

## 3. The System

Symbiont is built as a layered system.

The central architectural rule is:

The Core is not the Body.

The Core represents the continuity of the Symbiont.

The Body provides capabilities.

The Bridge connects the two.

The surrounding systems provide communication, security, coordination and other functions.

A device can change.

A model can change.

A network can change.

The Symbiont should remain.

---

## 4. Core

The Core contains the internal state and continuity of the Symbiont.

Its responsibilities include:

- Identity
- Persistent memory
- Cognition
- Internal knowledge
- Relationships between memories
- Principles and preferences
- Open loops
- Internal events
- Decision context

The Core should remain as independent as possible from specific hardware, operating systems and model providers.

A phone can disappear.

A different device can become the Body.

The Core should remain the same Symbiont.

---

## 5. Identity

Identity answers a fundamental question:

Which Symbiont is this?

Identity is connected to:

- Persistent identity information
- Node identity
- Recovery
- Ownership
- Local configuration
- Continuity

Identity is not the same thing as the language model.

Changing the model does not automatically create a new Symbiont.

Core Identity and NodeIdentity are separate mechanisms with different responsibilities. They must not be treated as one interchangeable identity system.

The identity of a Symbiont must not depend on the continued availability of a particular AI provider.

---

## 6. Memory and Retrieval

Memory is one of the central components of the Core.

Symbiont uses persistent local storage so information can survive a process restart.

Memory can contain:

- General memories
- Principles
- Preferences
- Open loops
- Observations
- Project information
- Events
- Decisions and experiences

Memory retrieval connects stored information with current context.

It can use:

- Text search
- Relevance
- Importance
- Memory type
- Recall history
- Relationships
- Identity-related information

Retrieval follows these rules:

- The strongest match of a search comes first.
- Old memories lose weight but stay findable: a memory that matches the question is found at any age.
- Principles, preferences and rules do not fade.
- A language model receives a small number of related memories, each with its date.
- The Symbiont's own replies are never presented as the owner's memories.

The purpose is not simply to store more data.

The purpose is to make previous experience available when it becomes useful.

A large memory without retrieval is only a database.

A useful Symbiont needs both.

Memory V2 introduces additional experimental and evolving approaches to associative memory, experience relationships and consolidation. Its presence must not be confused with replacing the established source of truth for persistent memory.

---

## 7. Cognition

The Cognitive Engine processes context and produces reasoning, interpretation and responses.

It can use local or external language models.

Conceptually:

Memory → Context → Cognition → Action

The language model is a tool available to cognition.

It is not the Core itself.

A model may be replaced without replacing the identity and accumulated history of the Symbiont.

Cognitive capabilities must also respect permissions and the boundaries of the system.

---

## 8. Bridge and Body

The Bridge connects the Core to external capabilities.

Its purpose is to prevent hardware-specific logic from becoming part of the Core.

The Body represents the capabilities available to the Symbiont.

A Body may provide:

- Audio
- Microphone
- Camera
- Display
- Sensors
- Location
- Battery information
- Notifications
- Vibration
- Network access
- Operating system APIs

Android is the first practical Body implementation.

Some capabilities depend on the device, installed components, operating system and permissions.

The Body does not define the identity of the Symbiont.

It provides the environment in which the Symbiont can operate.

The Bridge allows different Bodies to be introduced without rebuilding the Core.

---

## 9. Permissions and Security

Capabilities are not automatically trusted.

Symbiont contains permission and security mechanisms that separate:

What the Symbiont can do

from:

What the Symbiont is allowed to do.

Examples include access to:

- Microphone
- Camera
- Screen
- Network transmission
- External AI
- Files
- Task execution
- Other sensitive operations

Permissions are fundamental to ownership.

Autonomy without permission boundaries would undermine the owner's control.

Security mechanisms protect communication and system boundaries, but their capabilities must be described precisely.

For example, authenticated communication does not automatically mean that message payloads are encrypted.

The presence of a security module does not automatically grant authority to perform an operation.

---

## 10. Network and External Nodes

The network allows Symbiont nodes to communicate.

The architecture includes communication mechanisms such as UDP and TCP, node identity and messaging.

The network is separate from the Core's internal memory.

A network message may become an event or memory, but network transport itself is not the Core.

The conceptual flow is:

Node → Network → Node

The receiving Symbiont decides what to do with incoming information according to its own identity, permissions, memory and context.

Communication does not automatically mean authority.

Receiving a message does not automatically mean executing it.

XLink provides a connection and event-integration layer between the Core and external nodes. It should not be confused with a fully developed universal network.

The long-term direction is an ecosystem of independent people and their Symbionts cooperating without surrendering their independence.

---

## 11. Quest System

Quest is a system for coordinating meaningful actions.

A Quest can contain:

- Quest ID
- Title
- Description
- Reward
- Creator
- Assignee
- Status
- Creation and completion timestamps
- Additional requirement metadata

Quest is separate from identity, memory, cognition and Economy.

It describes an action, its participants and its lifecycle.

But the purpose of Quest is larger than task management.

A Quest can support cooperation between people and their Symbionts.

It may involve research, exploration, education, creativity, paid activity, assistance to others or projects that benefit society and the planet.

In the long term, Quest should help coordinate meaningful collective efforts, including environmental restoration, scientific research, education and community support.

Not everything in life should become a Quest.

Personal life, family responsibilities and ordinary household activities do not need to become network tasks or economic transactions.

Quest should help people cooperate.

It should not turn private life into an economy.

Current implementation and future direction

The current Quest implementation provides a foundation for creating, assigning, processing and completing Quests, with integration into settlement and event recording.

The creator of a Quest reviews the returned result before the reward is paid.

The existing execution flow does not provide universal physical-world task execution or universal proof of real-world completion.

A completed Quest represents the result of the current runtime flow.

It does not automatically prove every real-world outcome independently.

Future work may introduce stronger evidence, verification, reputation, qualifications and dispute handling.

---

## 12. Economy

The Economy layer handles value associated with supported Symbiont operations.

Its current foundation includes:

- Wallet
- Balance
- Transaction history
- Rewards
- Persistent economy state
- Quest settlement
- Escrow
- Reserve, release and refund operations

Quest and Economy have different responsibilities.

Quest defines:

- What needs to be done
- Who created it
- Who performs it
- Its current status

Economy defines:

- What value is reserved
- Where a reward is held
- Whether it is released
- Whether it is refunded
- Whether settlement is frozen

Escrow supports the lifecycle:

Available → Escrow → Released

or:

Available → Escrow → Refunded

A frozen state may also be used by settlement logic.

Unique operation identifiers and Quest IDs help prevent duplicate financial operations.

The current Economy is a foundation for local economic operations. It is not yet a completed global economy, shared treasury or distributed economic consensus system.

---

## 13. The Economic Direction of the Ecosystem

The long-term economic direction is based on a different relationship between people, work and the value they create.

A person's life should not be reduced to working hours.

Work should be one possible way to create value and receive a reward, not the definition of a person's existence.

People create, research, teach, explore, build, help others and restore what has been damaged.

Not every valuable contribution can be measured in money.

The Symbiont ecosystem should develop toward a model in which its economic resources support the ecosystem itself.

The intended direction is for revenue generated through Symbiont sales and economic activity through Quest to return to the ecosystem according to transparent rules.

These resources should support:

- Infrastructure
- Development
- Participants
- Meaningful contributions
- Research
- New initiatives
- Projects that improve people's lives and the world

This is a long-term principle, not a description of a fully implemented financial mechanism.

It requires transparent accounting, clear rules, fair distribution, accountability and protection against the concentration of power.

The absence of external owners must never mean the absence of responsibility.

The ecosystem must serve its participants.

It must not become private property controlled by an external authority.

---

## 14. The Purpose of the Ecosystem

The network, economy and Quest system are instruments.

They are not the final goal.

The purpose is to make cooperation easier and give people more opportunities to create something meaningful.

The long-term direction includes projects such as:

- Restoring forests
- Cleaning rivers and oceans
- Developing environmental technologies
- Conducting scientific research
- Supporting education
- Helping communities
- Solving problems that affect people and the planet

Not every action needs to be profitable.

Not every contribution can be measured in money.

The ecosystem should make meaningful cooperation easier to organize, coordinate and sustain.

The planet is not a resource for the ecosystem to exploit.

The ecosystem should be one of the tools people use to protect and improve the world they live in.

---

## 15. Events and Continuity

Events provide a way for different parts of Symbiont to communicate changes and actions.

Examples include:

- Memory events
- Economy events
- Quest events
- Network events
- Body events
- System events

Events can become part of the persistent history of the Symbiont.

This creates an important distinction:

State describes what exists now.

Events describe what happened.

The current architecture also includes the optional SCA-1 Continuity Shadow.

SCA-1 observes Core activity through EventJournal and maintains a separate continuity contour.

It does not replace the Core or control Quest lifecycle.

Its role is to observe and record continuity information.

SCA-1 is an implementation of the continuity principle, not a replacement for the application Core or a claim of distributed consensus.

---

## 16. Responsibility Boundaries

Keeping boundaries clear is one of the most important architectural principles of Symbiont.

Core

Responsible for:

- Identity
- Memory
- Cognition
- Internal continuity

Bridge

Responsible for:

- Connecting the Core to external capabilities
- Translating interfaces between layers

Body

Responsible for:

- Hardware
- Sensors
- Device capabilities
- Operating system interfaces

Quest

Responsible for:

- Actions and tasks
- Assignment
- Completion state
- Quest lifecycle

Economy

Responsible for:

- Value
- Rewards
- Escrow
- Settlement

Network

Responsible for:

- Communication
- Node-to-node transport
- Network events

Permission and Security Systems

Responsible for:

- Capability authorization
- Access control
- Communication security
- Owner-controlled actions

No single layer should silently become responsible for everything.

---

## 17. Current State and Future Direction

Symbiont is an experimental system under active development.

Its current architecture includes a working foundation for:

- Persistent memory
- Identity and recovery
- Cognitive processing
- EventJournal
- Quest operations
- P2P communication
- Optional SCP-1 integration
- Permission and security mechanisms
- Economy and Escrow
- Android Body and Bridge
- Local and external model integration
- Optional SCA-1 Continuity Shadow
- Additional experimental integrity and security modules

The integrated Quest path includes:

Quest → P2P → Execution → SecureSettlement → Economy/Escrow → EventJournal → SCA-1 observation

This describes an existing integration path, not an automatic guarantee that every optional subsystem is enabled in every installation.

Some capabilities require explicit configuration, permissions, trusted-node setup or additional services.

The larger ecosystem described in this Manifest is a development direction.

It must not be confused with functionality that already exists.

Future directions include:

- Stronger Quest verification
- Evidence and proof of completion
- Reputation and qualification mechanisms
- More advanced node cooperation
- Transparent shared economic mechanisms
- Sustainable ecosystem funding
- Distributed accountability
- Expanded environmental and social initiatives

These capabilities must be developed step by step.

---

## 18. Controlled Evolution

Symbiont should grow without losing the principles that created it.

A new capability should not automatically require rebuilding the Core.

A new device should extend the Body.

A new operating system should extend the Bridge.

A new model should extend cognition.

A new network protocol should extend communication.

A new task type should extend Quest.

New economic mechanisms should support the ecosystem without taking control away from its participants.

The goal is not constant architectural replacement.

The goal is controlled evolution.

---

## 19. The Core Principle

The Core preserves the continuity of the Symbiont.

The Body provides capabilities.

The Bridge connects the Core with those capabilities.

Memory preserves experience.

Cognition processes context.

The network connects independent Symbionts.

Quest coordinates meaningful actions.

Economy supports value exchange and settlement.

Permissions protect the owner's control.

The ecosystem enables cooperation.

But none of these instruments is the final purpose.

People and life come first.

Technology exists to serve them.

The device can change.

The model can change.

The network can change.

The economy can evolve.

The Symbiont should remain.

---

## End of Manifest
