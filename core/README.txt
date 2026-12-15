TAMS academic integrity patch

Files:
- academic_services.py: updated assessment completeness, term-specific class resolution,
  report calculations, class/subject broadsheet completeness, GPA/CGPA handling,
  viewer school scope, and student report permission checks.
- academic_views.py: included as the exact uploaded version. Its import of
  get_student_term_class_level is now satisfied by the updated academic_services.py;
  its report-card POST path already blocks VIEWER edits and checks report access.
- tests.py: removes temporary diagnostic prints and adds a viewer cross-school
  isolation test plus assertions for unavailable GPA/CGPA on incomplete reports.

Apply:
1. Back up your current core/academic_services.py, core/academic_views.py, and core/tests.py.
2. Copy these three files into your project's core/ folder, replacing the existing files.
3. Run:
   python manage.py check
   python manage.py test core

Important:
- No database migration is included or required by these code changes.
- I could run Python AST/syntax validation on the three files, but this environment
  does not have your Django project/database installed, so the Django tests must be
  run in your local project before merging/deploying.
