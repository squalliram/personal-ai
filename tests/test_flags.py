import json
import unittest
from io import BytesIO
from unittest.mock import Mock, patch
from uuid import UUID

from command_centre._atlas_sdk import AtlasClient, bucket, default_configuration
from command_centre.flags import Flags


class AtlasFlagsTests(unittest.TestCase):
    key = "overview-always-on-weekly-estimate"
    settings = {"ATLAS_BASE_URL": "https://atlas.example", "ATLAS_SDK_TOKEN": "sdk-test-credential"}

    def setUp(self):
        worker = patch("command_centre.flags.Thread")
        self.worker = worker.start()
        self.addCleanup(worker.stop)
        self.opener = Mock()
        transport = patch("command_centre._atlas_sdk.build_opener", return_value=self.opener)
        self.build_opener = transport.start()
        self.addCleanup(transport.stop)

    def configured(self, **overrides):
        return Flags.from_env({**self.settings, **overrides})

    def ruleset(self, config, *responses):
        self.opener.open.side_effect = None
        document = {"version": 1, "flags": {self.key: {"revision": 1, "configuration": config}}}
        response = BytesIO(json.dumps(document).encode())
        if responses:
            self.opener.open.side_effect = [response, *responses]
        else:
            self.opener.open.return_value = response

    def test_partial_and_invalid_configuration_do_not_start_a_worker_or_make_requests(self):
        for env in (
            {},
            {"ATLAS_BASE_URL": "https://atlas.example"},
            {"ATLAS_SDK_TOKEN": "sdk-test-credential"},
            {**self.settings, "ATLAS_BASE_URL": "http://atlas.example"},
            {**self.settings, "ATLAS_ENVIRONMENT": "invalid"},
        ):
            with self.subTest(env=env):
                flags = Flags.from_env(env)
                decision = flags.evaluate(self.key)
                flags._poll()
                self.assertIs(decision.value, False)
                self.assertFalse(flags.record_exposure(decision))
                self.assertFalse(flags.record_conversion(decision))
        self.build_opener.assert_not_called()
        self.worker.assert_not_called()
        self.opener.open.assert_not_called()

    def test_fails_closed_at_startup_on_refresh_failure_and_on_expired_rules(self):
        flags = self.configured()
        self.assertIs(flags.evaluate(self.key).value, False)
        self.worker.return_value.start.assert_called_once()
        self.opener.open.assert_not_called()
        self.opener.open.side_effect = OSError("offline")
        flags._poll()
        self.assertIs(flags.evaluate(self.key).value, False)

        config = default_configuration()
        config["enabled"] = True
        config["defaultAllocation"] = [{"variationKey": "on", "weight": 100}]
        self.ruleset(config)
        with patch("command_centre._atlas_sdk.time.monotonic", return_value=100):
            flags._poll()
            self.assertIs(flags.evaluate(self.key).value, True)
            self.assertIs(flags.evaluate("unknown").value, False)
        with patch("command_centre._atlas_sdk.time.monotonic", return_value=161):
            self.assertIs(flags.evaluate(self.key).value, False)

        self.ruleset(config)
        flags._poll()
        self.assertIs(flags.evaluate(self.key).value, True)
        self.opener.open.side_effect = ValueError("malformed response")
        flags._poll()
        self.assertIs(flags.evaluate(self.key).value, False)
        self.worker.return_value.start.assert_called_once()

    def test_only_boolean_variations_can_enable_a_feature_and_telemetry_is_opt_in(self):
        flags = self.configured()
        config = default_configuration()
        config["defaultAllocation"] = [{"variationKey": "on", "weight": 100}]
        self.ruleset(config)
        flags._poll()
        self.assertIs(flags.evaluate(self.key).value, False)

        config["enabled"] = True
        self.ruleset(config)
        flags._poll()
        decision = flags.evaluate(self.key)
        self.assertIs(decision.value, True)
        self.assertFalse(flags.record_exposure(decision))
        self.assertFalse(flags.record_conversion(decision))

        config["variations"][1]["value"] = "true"
        self.ruleset(config)
        flags._poll()
        self.assertIs(flags.evaluate(self.key).value, False)
        self.assertTrue(all(call.args[0].data is None for call in self.opener.open.call_args_list))

    def test_targets_locally_and_sends_only_aggregate_counts_without_pii_fields(self):
        subject = UUID("59dfba55-a9d0-4521-9490-e861b11fd1cb")
        flags = self.configured(ATLAS_COLLECT_COUNTS="1", ATLAS_ROLLOUT_ID=str(subject))
        config = default_configuration()
        config["enabled"] = True
        config["rules"] = [
            {
                "id": "pilot",
                "conditions": [{"attribute": "cohort", "operator": "equals", "value": "pilot"}],
                "variationKey": "on",
            }
        ]
        self.ruleset(config)
        flags._poll()
        request_count = self.opener.open.call_count
        treatment = flags.evaluate(self.key, attributes={"cohort": "pilot"})
        control = flags.evaluate(self.key, subject=subject, attributes={"cohort": "control"})
        self.assertIs(treatment.value, True)
        self.assertIs(control.value, False)
        self.assertTrue(flags.record_exposure(treatment))
        self.assertTrue(flags.record_conversion(treatment))
        self.assertTrue(flags.record_exposure(control))
        self.assertEqual(self.opener.open.call_count, request_count)

        self.ruleset(config, BytesIO(b'{"applied":2}'))
        flags._poll()
        first_get, next_get, post = [call.args[0] for call in self.opener.open.call_args_list]
        ruleset_url = "https://atlas.example/v1/environments/production/ruleset"
        for request in (first_get, next_get):
            self.assertEqual(request.full_url, ruleset_url)
            self.assertEqual(request.get_method(), "GET")
            self.assertIsNone(request.data)
        self.assertEqual(post.full_url, "https://atlas.example/v1/environments/production/counts")
        self.assertEqual(post.get_method(), "POST")
        self.assertEqual(set(post.headers), {"Authorization", "Accept", "Content-type"})
        self.assertEqual(
            json.loads(post.data),
            {
                "counts": [
                    {"flagKey": self.key, "variant": "on", "revision": 1, "exposures": 1, "conversions": 1},
                    {"flagKey": self.key, "variant": "off", "revision": 1, "exposures": 1, "conversions": 0},
                ]
            },
        )
        for private_value in (str(subject), "cohort", "pilot", "control", "email", "ip_address"):
            self.assertNotIn(private_value.encode(), post.data)

    def test_progressive_allocation_uses_a_stable_deployment_subject(self):
        subject = UUID("59dfba55-a9d0-4521-9490-e861b11fd1cb")
        flags = self.configured(ATLAS_ROLLOUT_ID=str(subject))
        config = default_configuration()
        config["enabled"] = True
        assignment = bucket(self.key, subject)
        for weight, expected in ((assignment / 2, False), ((assignment + 100) / 2, True)):
            config["defaultAllocation"] = [
                {"variationKey": "on", "weight": weight},
                {"variationKey": "off", "weight": 100 - weight},
            ]
            self.ruleset(config)
            flags._poll()
            self.assertIs(flags.evaluate(self.key).value, expected)
            self.assertIs(flags.evaluate(self.key, subject=subject).value, expected)

    def test_sdk_errors_do_not_escape_the_wrapper(self):
        client = Mock(spec=AtlasClient)
        flags = Flags(client)
        client.refresh.return_value = True
        flags._poll()
        for method in (client.evaluate, client.record_exposure, client.record_conversion, client.flush):
            method.side_effect = RuntimeError
        decision = flags.evaluate(self.key)
        self.assertIs(decision.value, False)
        self.assertFalse(flags.record_exposure(decision))
        self.assertFalse(flags.record_conversion(decision))
        flags._poll()
