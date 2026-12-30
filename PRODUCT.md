# Product direction

The product helps churches organize ministry schedules and retain related information.

## Participants

- View the ministry schedule in a calendar or a composition table.
- View the team, song list, notes, and checklists for each event.
- Receive assignment, removal, and change notifications in the browser.
- Receive rehearsal and event reminders, including multiple offsets such as one day and two hours.
- Visibility of other ministries' schedules remains an open product decision.

## Target architecture

- Core backend owns business rules, schedules, memberships, permissions, and event information.
- A Web Push worker delivers notifications and retries temporary failures.
- Web application provides participant and coordinator interfaces through the same core APIs.
- Keep scheduling rules out of clients. Introduce service boundaries incrementally.

## Current delivery

The web portal provides the monthly calendar, team compositions, personal assignments, profile photos
and covers, and approval for membership requests. Each team manages its event templates and chooses
the dates for single events or a month of events.

Coordinators and administrators can review and apply suggested assignments for vacant slots.
Scheduling uses ministry roles, event eligibility, existing duties and rotation across the current
and previous months.

Participants register and sign in on the website. Administrators can issue expiring recovery
links to members of their team. A local bootstrap command creates the first administrator and
issues a credential setup link.

Web Push supports invitation, assignment, replacement and reminder delivery. The roster displays
subscription status and the latest delivery check. Docker Compose separates the application and test
database. CI verifies the code and publishes the backend and frontend images.
