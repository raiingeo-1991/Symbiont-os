from core.node_identity import NodeIdentity
from tsk import TrustedSecurityKernel


def _register(tsk, node):
    network = 'registry-version-test'
    scopes = ['checkpoint.attest']
    key_id = tsk._witness_key_id(node.public_key)
    witness_id = tsk.node_id()
    return tsk.register_witness_authority(
        witness_tsk=tsk, node_identity=node, network_id=network,
        allowed_scopes=scopes,
        owner_confirmation=(f' AUTHORIZE WITNESS {witness_id} FOR NETWORK {network} '
                            f'KEY {key_id} SCOPES checkpoint.attest').strip(),
    )


def test_registry_version_advances_on_registration_and_revocation(tmp_path):
    tsk = TrustedSecurityKernel(root=tmp_path / 'tsk')
    node = NodeIdentity(tmp_path / 'witness.json')
    assert tsk.get_witness_registry_head()['sequence'] == 0
    assert _register(tsk, node)
    assert tsk.get_witness_registry_head()['sequence'] == 1
    assert _register(tsk, node)  # idempotent registration is not a mutation
    assert tsk.get_witness_registry_head()['sequence'] == 1
    witness_id = tsk.node_id()
    assert tsk.revoke_witness_authority(
        witness_id=witness_id, network_id='registry-version-test',
        reason='test revocation',
        owner_confirmation=f'REVOKE WITNESS {witness_id} FOR NETWORK registry-version-test',
    )
    assert tsk.get_witness_registry_head()['sequence'] == 2
    reloaded = TrustedSecurityKernel(root=tmp_path / 'tsk')
    assert reloaded.get_witness_registry_head()['sequence'] == 2
