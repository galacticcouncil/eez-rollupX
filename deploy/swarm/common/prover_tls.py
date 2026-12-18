"""Issue one private trust domain per Swarm testnet signer."""
import base64
import io
from pathlib import Path
import subprocess
import tarfile
import tempfile

ISSUER = Path(__file__).resolve().parents[3] / 'testing/kurtosis/scripts/mint-prover-tls.sh'
ROLES = ('composer', 'probe', 'signer-1', 'signer-2', 'signer-3')
NAMES = tuple('tls-' + role for role in ROLES)


def bundle(folder):
    # Only the role directory goes into the Swarm secret. The issuer key is discarded.
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as archive:
        archive.add(folder, arcname='.')
    return base64.b64encode(stream.getvalue()).decode('ascii')


def issue():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for signer in ROLES[2:]:
            authority = signer + ':50061'
            work = root / ('issue-' + signer)
            subprocess.run(['bash', str(ISSUER), str(work), 'shared', authority, '', '2190'],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            (work / 'signer').rename(root / signer)
            for source, client in [('composer', 'composer'), ('composer-b', 'probe')]:
                (root / client).mkdir(mode=0o700, exist_ok=True)
                (work / source / authority).rename(root / client / authority)
        return {'tls-' + role: bundle(root / role) for role in ROLES}
