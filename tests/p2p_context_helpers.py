"""Shared test helpers: build a P2PNetwork from a fake node.

Tests use small fake nodes. This helper adapts them to P2PNetworkContext with
late-bound lambdas, mirroring how Symbiont wires the real context.
"""
import symbiont_core as core


def context_from(node):
    permissions = lambda: getattr(node, "permissions", None)

    def check_permission(name):
        gate = permissions()
        return gate is not None and gate.check(name)

    return core.P2PNetworkContext(
        get_peers=lambda: node.peers,
        get_tsk=lambda: getattr(node, "tsk", None),
        node_id=lambda: node.identity.id(),
        node_public_key=lambda: node.identity.public_key(),
        profile_name=lambda: node.profile.name(),
        profile_role=lambda: node.profile.role(),
        battery=lambda: node.bodies.battery(),
        remember=lambda *args, **kwargs: node.memory.remember(*args, **kwargs),
        append_event=lambda event_type, payload: node.journal.append(event_type, payload),
        check_permission=check_permission,
        handle_quest=lambda request: node.quests.handle_incoming(request),
        receive_payment=lambda *args, **kwargs: node.economy.receive_quest_payment(*args, **kwargs),
    )


def build_network(node, **kwargs):
    network = core.P2PNetwork(context_from(node), **kwargs)
    # Test-only handle to the fake node. Production code never reads it.
    network.node = node
    return network
