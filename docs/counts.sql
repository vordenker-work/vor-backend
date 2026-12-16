SELECT 'students', count(*) FROM students
UNION ALL SELECT 'student_context', count(*) FROM student_context
UNION ALL SELECT 'recruiters', count(*) FROM recruiters
UNION ALL SELECT 'jobs', count(*) FROM jobs
UNION ALL SELECT 'job_applications', count(*) FROM job_applications
UNION ALL SELECT 'student_cvs', count(*) FROM student_cvs
ORDER BY 1;
