TAMS Academic Intelligence and Role-Scope Update

This is an updated project archive based on TAMS_Project_Review2.zip.
It includes the role-based academic access corrections and the first integrated
Academic Intelligence workspace.

IMPORTANT — APPLY SAFELY
1. Back up your current project and database.
2. In the project root, run `git status` and commit or stash any existing work.
3. Replace the project files with this archive, preserving the directory structure.
4. Activate your existing virtual environment.
5. Run:
   python manage.py check
   python manage.py makemigrations --check
   python manage.py migrate
   python manage.py test core
6. Test the teacher roles with separate accounts before deploying.

CHANGES

Role-based academic access
- Class-teacher assignments grant class responsibilities: attendance, weekly
  attendance preview, class broadsheet and report-card access for assigned classes.
- Subject-teacher assignments grant score entry and subject-broadsheet access only
  for the exact assigned class/subject pairs.
- A teacher holding both assignments receives both scopes without widening either.
- Subject teachers no longer inherit all subjects merely because they are class
  teachers in a class.
- The subject-broadsheet page filters classes and subjects to authorised pairs.
  Invalid query-string selections fall back to an allowed selection rather than
  displaying an avoidable permission warning.
- Attendance and weekly-register views reject subject-only users.
- Sidebar links now reflect academic assignments and administrative roles.
- Backend view and service checks remain in place; hiding links is not the only
  security control.

Score entry and report sheet
- Score Entry opens the existing full Subject Broadsheet with the selected term,
  class and subject. The button is shown only when those selections exist.
- The overall aggregate grade is blank. Individual subject grades remain intact.
- The report-sheet layout and existing diagnostic sections are retained.
- A compact previous-term percentage/GPA comparison is displayed when the
  previous term has complete results.

Academic Intelligence
- Adds a school/class/subject-scoped dashboard.
- Class teachers and administrators see class-level indicators; subject-only
  teachers see indicators for their assigned subjects only.
- Administrators can select an all-classes school overview.
- Analytics use completed marks; blank assessment components are not treated as
  zero. Incomplete results remain separate from completed results.
- Adds an intervention register with concern, action plan, responsible teacher,
  review date, status and outcome/follow-up.
- Intervention visibility is restricted to the user's assigned class or exact
  subject/class responsibilities.
- Existing individual result diagnostics, strengths/areas for support, GPA/CGPA,
  cumulative transcript and pathway guidance are preserved.

DATABASE
- Migration `core/migrations/0024_academicintervention.py` creates the new
  AcademicIntervention table. Run `python manage.py migrate` before using the
  intervention tracker.
- Existing student, score, attendance and report records are not rewritten.

VALIDATION STATUS
- All Python files passed syntax parsing and compileall.
- The Django system check and test suite were NOT executed in this preparation
  environment because Django is not installed here and package installation was
  unavailable. Run the commands above in your local virtual environment.
- Treat this as a review candidate until the Django checks, tests and manual
  role-based browser checks pass.

MANUAL ROLE TESTS
1. Class teacher only: sees only assigned class attendance, weekly register,
   class broadsheet and report cards; does not see Score Entry or Subject Broadsheet.
2. Subject teacher only: sees only assigned classes/subjects in Score Entry,
   Subject Broadsheet and Academic Intelligence; cannot access attendance,
   class broadsheet or report cards.
3. Teacher with both roles: sees the union of both sets of permitted features.
4. Academic administrator: can access school-wide academic features.
5. Viewer: can view school report cards/transcripts as permitted, but does not get
   teacher editing or subject-broadsheet privileges.
6. Try manually changing class and subject IDs in URLs; unauthorised combinations
   must never expose another class or subject's data.
