"""Five-year operational reserves cover every slot at the configured fee caps."""
import json
from decimal import Decimal
from pathlib import Path
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from stack_config import load

COMMON=Path(__file__).resolve().parents[1]
POLICY=json.loads((COMMON/'funding.json').read_text())


class FundingTest(unittest.TestCase):
    def test_reserves_cover_full_current_capacity_in_every_l1_slot_for_five_years(self):
        slots=(POLICY['years']*366*86400+POLICY['l1_slot_seconds']-1)//POLICY['l1_slot_seconds']
        fee=int(POLICY['fee_cap_wei'])
        # Osaka's per-transaction gas bound and current six-blob transaction cap.
        poster=slots*((1<<24)+6*131072)*fee
        builder=slots*(int(Decimal(POLICY['builder_subsidy_eth'])*10**18)+21000*fee)
        self.assertLess(poster,int(POLICY['poster_target_wei']))
        self.assertLess(builder,int(POLICY['builder_target_wei']))
        total=sum(int(POLICY[role+'_target_wei']) for role in ('builder','poster','deployer'))
        self.assertLess(total+30000*10**18,1000000*10**18)
        for network in ('localnet','lark'):
            env=load(COMMON.parent/network/'network.yml','l2')['services']['eez-node']['environment']
            self.assertEqual(int(env['EEZ_L1_POSTBATCH_MAX_FEE_PER_GAS']),fee)
            self.assertEqual(int(env['EEZ_L1_POSTBATCH_MAX_FEE_PER_BLOB_GAS']),fee)
            self.assertLessEqual(int(env['EEZ_L1_POSTBATCH_MIN_PRIORITY_FEE']),int(env['EEZ_L1_POSTBATCH_MAX_PRIORITY_FEE']))
            self.assertLess(int(env['EEZ_L1_POSTBATCH_MAX_PRIORITY_FEE']),fee)
