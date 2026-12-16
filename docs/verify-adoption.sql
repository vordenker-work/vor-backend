DO $$
BEGIN
    IF (SELECT version_num FROM alembic_version) IS DISTINCT FROM '0004_reconcile_preview'
       OR EXISTS (SELECT FROM student_cvs WHERE is_published OR projects <> '')
       OR EXISTS (SELECT FROM job_applications WHERE cv_snapshot IS NOT NULL OR cv_submitted_at IS NOT NULL)
       OR EXISTS (SELECT FROM jobs WHERE skills IS NULL OR cardinality(skills) <> 0)
    THEN
        RAISE EXCEPTION 'Unexpected revision or non-empty FP2 data during first adoption';
    END IF;
END $$;
