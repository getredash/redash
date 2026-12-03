import React, { useState } from "react";
import PropTypes from "prop-types";
import Modal from "antd/lib/modal";
import DatePicker from "antd/lib/date-picker";
import TimePicker from "antd/lib/time-picker";
import Select from "antd/lib/select";
import Radio from "antd/lib/radio";
import Tag from "antd/lib/tag";
import { capitalize, clone, isEqual, omitBy, isNil, isEmpty, sortBy } from "lodash";
import moment from "moment";
import { secondsToInterval, durationHumanize, pluralize, IntervalEnum, localizeTime } from "@/lib/utils";
import { wrap as wrapDialog, DialogPropType } from "@/components/DialogWrapper";
import { RefreshScheduleType, RefreshScheduleDefault, Moment } from "../proptypes";

import "./ScheduleDialog.css";

const WEEKDAYS_SHORT = moment.weekdaysShort();
const WEEKDAYS_FULL = moment.weekdays();
const WEEKDAYS_MIN = moment.weekdaysMin();
const DATE_FORMAT = "YYYY-MM-DD";
const HOUR_FORMAT = "HH:mm";
const { Option, OptGroup } = Select;
const DEFAULT_ACTIVE_HOURS = ["09:00", "18:00"];

function browserTimezone() {
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

function hasActiveWindow({ active_start: start, active_days: days }) {
  return !!start || !isEmpty(days);
}

// Active hours and days are kept in the time zone of the person who set them, so that
// windows don't shift across midnight or daylight saving time changes when converted to UTC.
function withTimezone(schedule) {
  return {
    ...schedule,
    timezone: hasActiveWindow(schedule) ? schedule.timezone || browserTimezone() : null,
  };
}

const ACTIVE_WINDOW_KEYS = ["active_start", "active_end", "active_days", "timezone"];

function clearActiveWindow(schedule) {
  return { ...schedule, active_start: null, active_end: null, active_days: null, timezone: null };
}

// Schedules without an active window are saved exactly as before, without empty active_* keys.
function withoutEmptyActiveWindow(schedule) {
  return omitBy(schedule, (value, key) => ACTIVE_WINDOW_KEYS.includes(key) && (isNil(value) || isEmpty(value)));
}

export function TimeEditor(props) {
  const [time, setTime] = useState(props.defaultValue);
  const showUtc = time && !time.isUTC();

  function onChange(newTime) {
    setTime(newTime);
    props.onChange(newTime);
  }

  return (
    <React.Fragment>
      <TimePicker allowClear={false} value={time} format={HOUR_FORMAT} minuteStep={5} onChange={onChange} />
      {showUtc && (
        <span className="utc" data-testid="utc">
          ({moment.utc(time).format(HOUR_FORMAT)} UTC)
        </span>
      )}
    </React.Fragment>
  );
}

TimeEditor.propTypes = {
  defaultValue: Moment,
  onChange: PropTypes.func.isRequired,
};

TimeEditor.defaultProps = {
  defaultValue: null,
};

class ScheduleDialog extends React.Component {
  static propTypes = {
    schedule: RefreshScheduleType,
    refreshOptions: PropTypes.arrayOf(PropTypes.number).isRequired,
    dialog: DialogPropType.isRequired,
  };

  static defaultProps = {
    schedule: RefreshScheduleDefault,
  };

  state = this.getState();

  getState() {
    const newSchedule = clone(this.props.schedule || ScheduleDialog.defaultProps.schedule);
    const { time, interval: seconds, day_of_week: day } = newSchedule;
    const { interval } = secondsToInterval(seconds);
    const [hour, minute] = time ? localizeTime(time).split(":") : [null, null];

    return {
      hour,
      minute,
      seconds,
      interval,
      dayOfWeek: day ? WEEKDAYS_SHORT[WEEKDAYS_FULL.indexOf(day)] : null,
      newSchedule,
    };
  }

  get intervals() {
    const ret = {
      [IntervalEnum.NEVER]: [],
    };
    this.props.refreshOptions.forEach((seconds) => {
      const { count, interval } = secondsToInterval(seconds);
      if (!(interval in ret)) {
        ret[interval] = [];
      }
      ret[interval].push([count, seconds]);
    });

    Object.defineProperty(this, "intervals", { value: ret }); // memoize

    return ret;
  }

  set newSchedule(newProps) {
    this.setState((prevState) => ({
      newSchedule: Object.assign(prevState.newSchedule, newProps),
    }));
  }

  setTime = (time) => {
    this.newSchedule = {
      time: moment(time).utc().format(HOUR_FORMAT),
    };
  };

  setInterval = (newSeconds) => {
    const { newSchedule } = this.state;
    const { interval: newInterval } = secondsToInterval(newSeconds);

    // resets to defaults
    if (newInterval === IntervalEnum.NEVER) {
      newSchedule.until = null;
    }
    if ([IntervalEnum.NEVER, IntervalEnum.MINUTES, IntervalEnum.HOURS].indexOf(newInterval) !== -1) {
      newSchedule.time = null;
    }
    if (newInterval !== IntervalEnum.WEEKS) {
      newSchedule.day_of_week = null;
    }
    if ([IntervalEnum.MINUTES, IntervalEnum.HOURS].indexOf(newInterval) === -1) {
      Object.assign(newSchedule, clearActiveWindow(newSchedule));
    }
    if (
      (newInterval === IntervalEnum.DAYS || newInterval === IntervalEnum.WEEKS) &&
      (!this.state.minute || !this.state.hour)
    ) {
      newSchedule.time = moment().hour("00").minute("15").utc().format(HOUR_FORMAT);
    }
    if (newInterval === IntervalEnum.WEEKS && !this.state.dayOfWeek) {
      newSchedule.day_of_week = WEEKDAYS_FULL[0];
    }

    newSchedule.interval = newSeconds;

    const [hour, minute] = newSchedule.time ? localizeTime(newSchedule.time).split(":") : [null, null];

    this.setState({
      interval: newInterval,
      seconds: newSeconds,
      hour,
      minute,
      dayOfWeek: newSchedule.day_of_week ? WEEKDAYS_SHORT[WEEKDAYS_FULL.indexOf(newSchedule.day_of_week)] : null,
    });

    this.newSchedule = newSchedule;
  };

  setScheduleUntil = (_, date) => {
    this.newSchedule = { until: date };
  };

  setWeekday = (e) => {
    const dayOfWeek = e.target.value;
    this.setState({ dayOfWeek });
    this.newSchedule = {
      day_of_week: dayOfWeek ? WEEKDAYS_FULL[WEEKDAYS_SHORT.indexOf(dayOfWeek)] : null,
    };
  };

  setActiveHoursToggle = (e) => {
    const [start, end] = e.target.value ? DEFAULT_ACTIVE_HOURS : [null, null];
    this.newSchedule = withTimezone({ ...this.state.newSchedule, active_start: start, active_end: end });
  };

  setActiveHours = (key, time) => {
    this.newSchedule = { [key]: moment(time).format(HOUR_FORMAT) };
  };

  toggleActiveDay = (day, checked) => {
    const days = (this.state.newSchedule.active_days || []).filter((d) => d !== day);
    if (checked) {
      days.push(day);
    }
    this.newSchedule = withTimezone({
      ...this.state.newSchedule,
      active_days: isEmpty(days) ? null : sortBy(days, (d) => WEEKDAYS_FULL.indexOf(d)),
    });
  };

  setUntilToggle = (e) => {
    const date = e.target.value ? moment().format(DATE_FORMAT) : null;
    this.setScheduleUntil(null, date);
  };

  save() {
    const { newSchedule } = this.state;
    const hasChanged = () => {
      const newCompact = omitBy(newSchedule, isNil);
      const oldCompact = omitBy(this.props.schedule, isNil);
      return !isEqual(newCompact, oldCompact);
    };

    // save if changed
    if (hasChanged()) {
      if (newSchedule.interval) {
        this.props.dialog.close(withoutEmptyActiveWindow(newSchedule));
      } else {
        this.props.dialog.close(null);
      }
    }
    this.props.dialog.dismiss();
  }

  render() {
    const { dialog } = this.props;
    const {
      interval,
      minute,
      hour,
      seconds,
      newSchedule: { until, active_start: activeStart, active_end: activeEnd, active_days: activeDays, timezone },
    } = this.state;
    const supportsActiveWindow = [IntervalEnum.MINUTES, IntervalEnum.HOURS].indexOf(interval) !== -1;

    return (
      <Modal {...dialog.props} title="Refresh Schedule" className="schedule" onOk={() => this.save()}>
        <div className="schedule-component">
          <h5>Refresh every</h5>
          <div data-testid="interval">
            <Select className="input" value={seconds} onChange={this.setInterval} dropdownMatchSelectWidth={false}>
              <Option value={null} key="never">
                Never
              </Option>
              {Object.keys(this.intervals)
                .filter((int) => !isEmpty(this.intervals[int]))
                .map((int) => (
                  <OptGroup label={capitalize(pluralize(int))} key={int}>
                    {this.intervals[int].map(([cnt, secs]) => (
                      <Option value={secs} key={`${int}-${cnt}`}>
                        {durationHumanize(secs)}
                      </Option>
                    ))}
                  </OptGroup>
                ))}
            </Select>
          </div>
        </div>
        {[IntervalEnum.DAYS, IntervalEnum.WEEKS].indexOf(interval) !== -1 ? (
          <div className="schedule-component">
            <h5>On time</h5>
            <div data-testid="time">
              <TimeEditor defaultValue={hour ? moment().hour(hour).minute(minute) : null} onChange={this.setTime} />
            </div>
          </div>
        ) : null}
        {IntervalEnum.WEEKS === interval ? (
          <div className="schedule-component">
            <h5>On day</h5>
            <div data-testid="weekday">
              <Radio.Group size="medium" defaultValue={this.state.dayOfWeek} onChange={this.setWeekday}>
                {WEEKDAYS_SHORT.map((day) => (
                  <Radio.Button value={day} key={day} className="input">
                    {day[0]}
                  </Radio.Button>
                ))}
              </Radio.Group>
            </div>
          </div>
        ) : null}
        {supportsActiveWindow ? (
          <div className="schedule-component multiline">
            <h5>Active hours</h5>
            <div className="active-hours" data-testid="active-hours">
              <Radio.Group size="medium" value={!!activeStart} onChange={this.setActiveHoursToggle}>
                <Radio value={false}>All day</Radio>
                <Radio value>Between</Radio>
              </Radio.Group>
              {activeStart ? (
                <div className="active-hours-range">
                  <TimePicker
                    size="small"
                    allowClear={false}
                    format={HOUR_FORMAT}
                    minuteStep={5}
                    value={moment(activeStart, HOUR_FORMAT)}
                    onChange={(time) => this.setActiveHours("active_start", time)}
                  />
                  <span>and</span>
                  <TimePicker
                    size="small"
                    allowClear={false}
                    format={HOUR_FORMAT}
                    minuteStep={5}
                    value={moment(activeEnd, HOUR_FORMAT)}
                    onChange={(time) => this.setActiveHours("active_end", time)}
                  />
                </div>
              ) : null}
            </div>
          </div>
        ) : null}
        {supportsActiveWindow ? (
          <div className="schedule-component multiline">
            <h5>On days</h5>
            <div className="active-days" data-testid="active-days">
              {WEEKDAYS_FULL.map((day, index) => (
                <Tag.CheckableTag
                  key={day}
                  checked={(activeDays || []).includes(day)}
                  onChange={(checked) => this.toggleActiveDay(day, checked)}
                >
                  {WEEKDAYS_MIN[index]}
                </Tag.CheckableTag>
              ))}
              {isEmpty(activeDays) ? <div className="hint">Every day</div> : null}
              {timezone ? (
                <div className="hint" data-testid="active-timezone">
                  Active hours and days are in {timezone}
                </div>
              ) : null}
            </div>
          </div>
        ) : null}
        {interval !== IntervalEnum.NEVER ? (
          <div className="schedule-component">
            <h5>Ends</h5>
            <div className="ends" data-testid="ends">
              <Radio.Group size="medium" value={!!until} onChange={this.setUntilToggle}>
                <Radio value={false}>Never</Radio>
                <Radio value>On</Radio>
              </Radio.Group>
              {until ? (
                <DatePicker
                  size="small"
                  className="datepicker"
                  value={moment(until)}
                  allowClear={false}
                  format={DATE_FORMAT}
                  onChange={this.setScheduleUntil}
                />
              ) : null}
            </div>
          </div>
        ) : null}
      </Modal>
    );
  }
}

export default wrapDialog(ScheduleDialog);
