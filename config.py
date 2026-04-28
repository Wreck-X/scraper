from pathlib import Path

OUTPUT_DIR = Path(__file__).parent / "downloads"
STATE_FILE = Path(__file__).parent / "state.json"

GRADE_LEVELS = [
    "grade-08",
    "grade-09",
    "grade-10",
    "grade-11",
    "grade-12",
    "college-year-1-freshman",
    "college-year-2-sophomore",
    "college-year-3-junior",
    "college-year-4-senior",
]

SUBJECTS = {
    "grade-08": ["math", "science", "english", "social-studies", "computer-science"],
    "grade-09": ["algebra-1", "biology", "english", "world-history", "computer-science"],
    "grade-10": ["geometry", "chemistry", "english", "us-history", "spanish"],
    "grade-11": ["algebra-2", "physics", "english", "us-history", "economics"],
    "grade-12": ["calculus", "physics", "ap-english", "government", "statistics"],
    "college-year-1-freshman": ["calculus-i", "intro-cs", "writing", "economics-101", "chemistry-i"],
    "college-year-2-sophomore": ["linear-algebra", "data-structures", "organic-chemistry", "statistics", "philosophy"],
    "college-year-3-junior": ["algorithms", "machine-learning", "microeconomics", "thermodynamics", "literature"],
    "college-year-4-senior": ["compilers", "distributed-systems", "econometrics", "capstone", "senior-thesis"],
}

ASSIGNMENT_TYPES = [
    "problem-set",
    "essay-prompt",
    "lab-report",
    "research-paper-prompt",
    "worksheet",
    "project-brief",
    "exam-or-midterm",
    "reading-response",
    "coding-assignment",
    "case-study",
]

FILE_FORMATS = [
    "pdf",
    "docx",
    "doc",
    "pptx",
    "ppt",
    "xlsx",
    "csv",
    "txt",
    "md",
    "html",
    "tex",
    "ipynb",
    "py",
    "zip",
]

# Concrete starting places the agent can explore. These are all well-known
# open-education sites that publish real assignment artifacts.
SOURCE_HINTS = [
    "https://ocw.mit.edu/",
    "https://cs50.harvard.edu/",
    "https://openstax.org/",
    "https://www.ck12.org/",
    "https://oyc.yale.edu/",
    "https://openlearn.open.ac.uk/",
    "https://www.commonlit.org/",
    "https://illustrativemathematics.org/",
    "https://www.khanacademy.org/",
    "https://teachnlearnchem.com/",
    "https://www.readwritethink.org/",
]

TARGET_PER_LEVEL = 12
MAX_TURNS_PER_LEVEL = 60
