from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
import sys
import os
import json

sys.path.append(os.path.join(os.path.dirname(__file__), ".."))

from static_analysis.analyzer import analyze_code
from static_analysis.analyze_project import analyze_project
from rag.retrieve import get_rubric_for_rule
from rag.rule_metadata import get_severity, sort_by_severity
from llm.generate_feedback import generate_batch_feedback
from exam_mode.full_exam_pipeline import run_full_exam_evaluation, run_full_exam_evaluation_project
from exam_mode.language_check import check_language_matches
from exam_mode.entry_point_resolver import EntryPointError
from project_utils.zip_extractor import extract_zip_safely, cleanup_project_dir, UnsafeZipError
from static_analysis.generic_analyzer import analyze_generic
from exam_mode.language_config import is_language_supported_for_execution
from progress.db import init_db, save_submission, get_previous_submission, save_exam_submission
from progress.diff import compare_submissions, compute_quality_score
from auth.routes import router as auth_router
from auth.dependencies import get_current_user_optional
from progress.db import get_user_history, get_submission_by_id
from fastapi import Depends
from auth.dependencies import get_current_user_optional, require_teacher
from project_utils.text_extraction import extract_text_from_file, UnsupportedFileTypeError, TextExtractionError

app = FastAPI(title="Code Evaluation API")
init_db()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)

@app.get("/")
def root():
    return {"message": "Code Evaluation API is running"}


@app.post("/analyze")
def analyze(file: UploadFile = File(...), current_user=Depends(get_current_user_optional)):
    user_id = current_user["username"] if current_user else None
    content = file.file.read()
    filename = file.filename or ""

    if filename.lower().endswith(".zip"):
        try:
            project_dir = extract_zip_safely(content)
        except UnsafeZipError as e:
            raise HTTPException(status_code=400, detail=f"Unsafe or invalid zip file: {e}")

        try:
            report = analyze_project(project_dir)

            for rel_path, file_result in report["per_file"].items():
                if not file_result["issues"]:
                    continue

                full_path = os.path.join(project_dir, rel_path)
                with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                    file_source = f.read()

                issues_with_rubrics = []
                for issue in file_result["issues"]:
                    rubric = get_rubric_for_rule(issue["rule_id"])
                    issues_with_rubrics.append({
                        "rule_id": issue["rule_id"],
                        "issue": issue["message"],
                        "rubric": rubric,
                    })

                feedback_list = generate_batch_feedback(issues_with_rubrics, file_source)

                feedback_by_rule_id = {}
                for entry in feedback_list:
                    feedback_by_rule_id.setdefault(entry.get("rule_id"), []).append(entry)

                for issue in file_result["issues"]:
                    matches = feedback_by_rule_id.get(issue["rule_id"], [])
                    match = matches.pop(0) if matches else None
                    issue["feedback"] = match.get("feedback") if match else None
                    issue["suggested_fix"] = match.get("suggested_fix") if match else None
                    issue["severity"] = get_severity(issue["rule_id"])

            for issue in report["issues"]:
                issue["severity"] = get_severity(issue["rule_id"])
                file_issues = report["per_file"][issue["file"]]["issues"]
                match = next(
                    (fi for fi in file_issues if fi["rule_id"] == issue["rule_id"] and fi["message"] == issue["message"]),
                    None,
                )
                if match:
                    issue["feedback"] = match.get("feedback")
                    issue["suggested_fix"] = match.get("suggested_fix")

            report["issues"] = sort_by_severity(report["issues"])

            if user_id:
                quality_score = compute_quality_score(report["issues"])
                previous = get_previous_submission(user_id, filename)
                if previous:
                    report["progress"] = compare_submissions(previous["issues"], report["issues"])
                save_submission(user_id, filename, report["issues"], quality_score, report["total_lines_of_code"])

            return report

        finally:
            cleanup_project_dir(project_dir)

    else:
        try:
            source_code = content.decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(status_code=400, detail="File is not valid UTF-8 text.")

        if filename.lower().endswith(".py"):
            try:
                result = analyze_code(source_code)
            except SyntaxError as e:
                raise HTTPException(status_code=400, detail=f"Invalid Python syntax: {e}")
        else:
            result = analyze_generic(source_code)

        issues_with_rubrics = []
        for issue in result["issues"]:
            rule_id = issue["rule_id"]
            rubric = get_rubric_for_rule(rule_id)
            issues_with_rubrics.append({
                "rule_id": rule_id,
                "issue": issue["message"],
                "rubric": rubric,
            })

        feedback_list = generate_batch_feedback(issues_with_rubrics, source_code)

        feedback_by_rule_id = {}
        for entry in feedback_list:
            feedback_by_rule_id.setdefault(entry.get("rule_id"), []).append(entry)

        for issue in result["issues"]:
            rule_id = issue["rule_id"]
            matches = feedback_by_rule_id.get(rule_id, [])
            match = matches.pop(0) if matches else None
            issue["feedback"] = match.get("feedback") if match else None
            issue["suggested_fix"] = match.get("suggested_fix") if match else None
            issue["severity"] = get_severity(rule_id)

        result["issues"] = sort_by_severity(result["issues"])

        if user_id:
            quality_score = compute_quality_score(result["issues"])
            previous = get_previous_submission(user_id, filename)
            if previous:
                result["progress"] = compare_submissions(previous["issues"], result["issues"])
            save_submission(user_id, filename, result["issues"], quality_score, result["lines_of_code"])

        return result

@app.get("/history")
def history(current_user=Depends(get_current_user_optional)):
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return get_user_history(current_user["username"])

@app.get("/history/{submission_id}")
def history_detail(submission_id: int, current_user=Depends(get_current_user_optional)):
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required.")
    submission = get_submission_by_id(current_user["username"], submission_id)
    if submission is None:
        raise HTTPException(status_code=404, detail="Submission not found.")
    return submission

@app.post("/evaluate-exam")
def evaluate_exam(
    code_file: UploadFile = File(...),
    instructions_file: UploadFile = File(...),
    language: str = Form(default="python"),
    entry_point: str = Form(default=None),
    current_user=Depends(require_teacher),
):
    code_content = code_file.file.read()
    instructions_content = instructions_file.file.read()
    code_filename = code_file.filename or ""

    instructions_filename = instructions_file.filename or "instructions.txt"

    try:
        instructions = extract_text_from_file(instructions_filename, instructions_content)
    except UnsupportedFileTypeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except TextExtractionError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # No hard restriction here anymore — unsupported languages for execution
    # are handled gracefully downstream (constraint checking still works;
    # execution reports a clear infra_error instead of crashing).
    if code_filename.lower().endswith(".zip"):
        try:
            project_dir = extract_zip_safely(code_content)
        except UnsafeZipError as e:
            raise HTTPException(status_code=400, detail=f"Unsafe or invalid zip file: {e}")

        try:
            result = run_full_exam_evaluation_project(
                instructions=instructions,
                project_dir=project_dir,
                language=language,
                requested_entry_point=entry_point,
            )
            if "error" in result:
                raise HTTPException(status_code=400, detail=result["error"])
            save_exam_submission(current_user["username"], code_filename, result)
            return result
        finally:
            cleanup_project_dir(project_dir)

    else:
        try:
            student_code = code_content.decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(status_code=400, detail="Code file is not valid UTF-8 text.")

        language_warning = check_language_matches(student_code, language)
        if language_warning:
            raise HTTPException(status_code=400, detail=language_warning)

        try:
            result = run_full_exam_evaluation(
                instructions=instructions,
                student_code=student_code,
                language=language,
            )
        except SyntaxError as e:
            raise HTTPException(status_code=400, detail=f"Invalid {language} syntax: {e}")

        save_exam_submission(current_user["username"], code_filename, result)
        return result