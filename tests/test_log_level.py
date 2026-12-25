"""The level of the runner's logger: a new runner sets logging.ERROR, and
set_log_level(name) sets logging's level of the same name for each of ECLog's
four names, so a record below it does not pass and one at it does; a name of
none of the four raises KeyError."""
import logging

import pytest

from ethernity_cloud_runner_py.enums import ECLog
from ethernity_cloud_runner_py.runner import EthernityCloudRunner


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.NOTSET)
        self.levels = []

    def emit(self, record):
        self.levels.append(record.levelno)


@pytest.mark.parametrize("name", ["ERROR", "WARNING", "INFO", "DEBUG"])
def test_a_record_below_the_level_set_does_not_pass_and_one_at_it_does(name):
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    assert runner.logger.level == logging.ERROR
    runner.set_log_level(name.lower())
    level = getattr(logging, name)
    assert (runner.logger.level, runner.log_level) == (level, ECLog[name])
    records = _Records()
    runner.logger.addHandler(records)
    try:
        for each in (logging.DEBUG, logging.INFO, logging.WARNING, logging.ERROR):
            runner.logger.log(each, "a record of the test's own")
    finally:
        runner.logger.removeHandler(records)
    assert records.levels == [each for each in (logging.DEBUG, logging.INFO, logging.WARNING, logging.ERROR)
                              if each >= level]


def test_after_warning_a_record_of_info_does_not_pass_and_one_of_warning_does():
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    runner.set_log_level("WARNING")
    assert not runner.logger.isEnabledFor(logging.INFO) and runner.logger.isEnabledFor(logging.WARNING)


def test_a_name_of_none_of_the_four_is_refused():
    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    with pytest.raises(KeyError):
        runner.set_log_level("VERBOSE")
    assert runner.logger.level == logging.ERROR
