import dayjs, { type Dayjs } from "dayjs";
import timezone from "dayjs/plugin/timezone";
import utc from "dayjs/plugin/utc";

dayjs.extend(utc);
dayjs.extend(timezone);

export const serviceTimezone = "Europe/Saratov";
export const serviceNow = () => dayjs().tz(serviceTimezone);
export const serviceDate = (timestamp: string) =>
  dayjs(timestamp).tz(serviceTimezone);
export const serviceWallTime = (date: Dayjs) =>
  dayjs.tz(date.format("YYYY-MM-DDTHH:mm:ss"), serviceTimezone);
