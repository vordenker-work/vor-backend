-- PostgreSQL CreateTable output from 042fdeb6c399d3ee1a2ba3a7242d02a7b50231a5.
-- Frozen independently of the migrations and current ORM.
CREATE TABLE recruiters (
    id UUID NOT NULL,
    email VARCHAR(255) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    name VARCHAR(255) NOT NULL,
    title VARCHAR(255) NOT NULL,
    bio TEXT NOT NULL,
    skills TEXT NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (email)
);
CREATE TABLE students (
    id UUID NOT NULL,
    email VARCHAR(255) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    username VARCHAR(50) NOT NULL,
    display_name VARCHAR(255),
    major VARCHAR(255),
    student_year INTEGER NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (email),
    UNIQUE (username)
);
CREATE TABLE jobs (
    id SERIAL NOT NULL,
    recruiter_id UUID,
    posted_by VARCHAR(255) NOT NULL,
    title VARCHAR(255) NOT NULL,
    company VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    salary VARCHAR(120) NOT NULL,
    location VARCHAR(255) NOT NULL,
    status VARCHAR(20) NOT NULL,
    logo TEXT NOT NULL,
    gpa VARCHAR(50) NOT NULL,
    languages VARCHAR(255) NOT NULL,
    other_reqs TEXT NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(recruiter_id) REFERENCES recruiters (id) ON DELETE SET NULL
);
CREATE TABLE student_context (
    id UUID NOT NULL,
    student_id UUID NOT NULL,
    raw_input JSONB NOT NULL,
    ai_plan JSONB,
    ai_status VARCHAR(50) NOT NULL,
    ai_last_error TEXT,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (student_id),
    FOREIGN KEY(student_id) REFERENCES students (id) ON DELETE CASCADE
);
CREATE TABLE student_cvs (
    id SERIAL NOT NULL,
    student_id UUID,
    email VARCHAR(255) NOT NULL,
    name VARCHAR(255) NOT NULL,
    major VARCHAR(255) NOT NULL,
    university VARCHAR(255) NOT NULL,
    gpa FLOAT NOT NULL,
    skills TEXT NOT NULL,
    languages VARCHAR(255) NOT NULL,
    bio TEXT NOT NULL,
    avatar TEXT NOT NULL,
    certificates TEXT NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(student_id) REFERENCES students (id) ON DELETE SET NULL,
    UNIQUE (email)
);
CREATE TABLE job_applications (
    id SERIAL NOT NULL,
    job_id INTEGER NOT NULL,
    student_id UUID,
    user_email VARCHAR(255) NOT NULL,
    student_name VARCHAR(255) NOT NULL,
    student_major VARCHAR(255) NOT NULL,
    student_year INTEGER NOT NULL,
    status VARCHAR(30) NOT NULL,
    applied_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_job_application_email_job UNIQUE (user_email, job_id),
    FOREIGN KEY(job_id) REFERENCES jobs (id) ON DELETE CASCADE,
    FOREIGN KEY(student_id) REFERENCES students (id) ON DELETE SET NULL
);
