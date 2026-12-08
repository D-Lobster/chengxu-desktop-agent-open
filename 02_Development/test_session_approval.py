import unittest
from unittest.mock import Mock
from agent import Agent


class SessionApprovalTests(unittest.TestCase):
    def test_session_grant_suppresses_following_prompts(self):
        callback = Mock(side_effect=["all"])
        agent = Agent(".", approval_callback=callback)
        try:
            self.assertTrue(agent._approve("first command"))
            self.assertTrue(agent._approve("second command"))
            self.assertTrue(agent._approve("third command"))
            callback.assert_called_once_with("first command")
            self.assertTrue(agent.approve_all_session)
        finally:
            agent.close()

    def test_one_time_approval_does_not_grant_session(self):
        callback = Mock(return_value=True)
        agent = Agent(".", approval_callback=callback)
        try:
            self.assertTrue(agent._approve("first command"))
            self.assertTrue(agent._approve("second command"))
            self.assertEqual(callback.call_count, 2)
            self.assertFalse(agent.approve_all_session)
        finally:
            agent.close()

    def test_denial_does_not_grant_session(self):
        callback = Mock(return_value=False)
        agent = Agent(".", approval_callback=callback)
        try:
            self.assertFalse(agent._approve("blocked command"))
            self.assertFalse(agent.approve_all_session)
        finally:
            agent.close()

    def test_session_grant_is_isolated_between_agent_instances(self):
        callback_a = Mock(side_effect=["all"])
        callback_b = Mock(return_value=False)
        agent_a = Agent(".", approval_callback=callback_a)
        agent_b = Agent(".", approval_callback=callback_b)
        try:
            self.assertTrue(agent_a._approve("grant device A"))
            self.assertTrue(agent_a._approve("next operation on A"))
            self.assertFalse(agent_b._approve("operation on device B"))
            callback_a.assert_called_once_with("grant device A")
            callback_b.assert_called_once_with("operation on device B")
            self.assertTrue(agent_a.approve_all_session)
            self.assertFalse(agent_b.approve_all_session)
        finally:
            agent_a.close()
            agent_b.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
