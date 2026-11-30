# Dialogue Script — Intelligent Vehicle Loan Advisor

Speaker notes for `Vehicle_Loan_Advisor.pptx`. Read naturally and expect about 1 minute per slide.

---

## Slide 1 — Title

> Good morning, everyone. I'm Saravanan, and this is my capstone project, the **Intelligent Vehicle Loan Advisor**.
> It answers four things for a car-loan customer: whether they're eligible, how much they can borrow, which cars they can afford, and why the decision came out the way it did.
> The theme is *Design it, Build it, Defend it*, so I'll cover what it does, how I built it, and why I trust its results.

---

## Slide 2 — The Problem

> When someone buys a car on a loan, they usually have five questions.
> **Am I eligible?** The rules are buried in long policy documents.
> **How much can I get?** People work out EMI and repayment capacity by hand.
> **Which cars?** The loan amount doesn't tell you which car you can actually buy.
> **Car details?** Brochures are long, and different people give different answers.
> **Why?** Lending decisions are hard to explain and hard to audit.
> So my goal was to make lending decisions **fast, consistent, and explainable**.

---

## Slide 3 — Our Solution

> One advisor answers all five questions and shows the evidence for each answer.
> For eligibility, you get Approved or Rejected with clause-level reasons. For example, "credit score 580 versus the required 650, clause NW-2.1."
> For the loan amount, you get the amount, EMI, interest rate, and processing fee, along with the step-by-step calculation.
> For cars, you get a shortlist from 38 variants, with the EMI and the upfront cash for each one.
> For car questions, the answer comes from that car's brochure. If the brochure doesn't have it, the advisor says "I don't know."
> One note: all the data is **synthetic**, so treat the results as a simulation and not a real loan sanction.

---

## Slide 4 — Design Principle: AI Informs, Policy Controls

> This is the most important slide. **AI informs, policy controls.**
> The **Policy Engine** is plain, deterministic Python rules plus exact money calculations, and it makes the **final decision**.
> The **ML model** is a Gradient Boosting risk score. The score has to be at least 0.83, and the model can only make approval **stricter**. It can never approve someone the rules have rejected.
> **Gemini**, the LLM, is optional. It only writes friendly explanations and **cannot approve or reject** anyone.
> The outcomes work like this. Missing data gives INCOMPLETE. If any rule fails, the result is REJECTED. If the rules pass but the ML score is too low, the result is still REJECTED. Only when everything passes do we get APPROVED.

---

## Slide 5 — Architecture

> Here's how the pieces connect.
> There are two kinds of users. **Customers** use a **Streamlit** app on port 8501 that has five tabs. **Lender staff**, meaning officers and admins, use a **Next.js dashboard** on port 3000 to see cases, audit logs, and policies. Staff sign in through SSO.
> Both screens call the **same FastAPI backend** on port 8000, with endpoints like `/predict`, `/loan-amount`, `/vehicles`, and `/explain`. The dashboard goes through a secure BFF proxy. Every request passes login and role checks before it reaches the services.
> Behind the backend are the Policy Engine, the ML model, RAG search over policies and brochures, and Gemini as an optional extra.
> Data is stored in **SQLite** for local runs and **PostgreSQL with Row-Level Security** in production. The model and the vector index are loaded from saved files.

---

## Slide 6 — How One Eligibility Check Flows

> Let me walk through one request.
> First, the customer fills in income, credit score, loan amount, and tenure. Streamlit sends a `POST /predict`.
> The backend loads the applicant's data and **that lender's policy**, then runs the rules: credit score, income, existing loans, and debt-service ratio.
> If any rule fails, the result is **REJECTED**, and it shows the actual value against the rule, for example 580 against at least 650.
> If all the rules pass, the **ML risk score** runs, and anything below 0.83 is also rejected.
> If the score passes, we calculate the EMI, rate, and fee, then **save the evidence**: the decision, a hash fingerprint, and an audit log entry.
> The screen then shows the result.
> Later, the user can click "Explain this decision." RAG finds the matching policy text, and a template or Gemini writes the explanation. That explanation is checked against the saved decision, so it can never change it.

---

## Slide 7 — Technology Stack

> Here's the tech stack.
> The frontends are **Streamlit** for customers and **Next.js with React and TypeScript** for staff.
> The backend is **FastAPI** on Python 3.12, with SQLAlchemy and Alembic for database migrations.
> For ML I used **scikit-learn**, pandas, and Jupyter notebooks.
> For GenAI there's a **TF-IDF vector index**, plus optional **Google Gemini**.
> Data runs on SQLite or PostgreSQL, with **Redis and BullMQ** for background jobs.
> Security covers **OIDC SSO**, roles, multi-tenant RLS, and the BFF proxy.
> For DevOps I used **Docker Compose, Kubernetes, Terraform for AWS, and GitHub Actions** for CI.

---

## Slide 8 — How the Loan Amount Is Calculated

> Let's take a real example. Income is ₹85,000, the existing EMI is ₹12,000, the credit score is 745, and the customer asks for ₹8 lakh over 60 months.
> **Step 1:** Total EMIs can't exceed 50% of income, so the budget is ₹42,500 minus ₹12,000, which leaves **₹30,500 a month**.
> **Step 2:** A score of 745 falls in the 700–749 band, so the rate is **9.75%**.
> **Step 3:** ₹30,500 a month can repay up to about **₹14.43 lakh**.
> **Step 4:** We offer the smaller of the request and the capacity, so **₹8 lakh at an EMI of ₹16,899**.
> **Step 5:** The fee is 1%, so **₹8,000**, which falls within the ₹2,500 minimum and ₹15,000 maximum.
> **Step 6:** For each car, we fund at most **85% of the on-road price**. The customer pays the rest plus the fee.
> All of this is exact maths with no AI involved, and every step cites a policy clause.

---

## Slide 9 — Machine Learning Model

> The model is trained on **12,000 cleaned synthetic loan records**, split 80/20 into 9,600 for training and 2,400 for testing.
> I compared four models. **Gradient Boosting** won with a cross-validated ROC AUC of **0.963** and the **lowest business cost** per application.
> On the test set it got an ROC AUC of 0.96, **94% precision**, **79% recall**, and only **5.6% false approvals**.
> The 0.83 threshold isn't arbitrary. I assumed a wrong approval costs **five times** as much as a wrong rejection, and picked the threshold that minimises that cost.
> The model uses 12 features, including income, score, employment, EMIs, loan amount, tenure, down payment, and three ratios.
> On fairness: **no gender, age, religion, or region** is used.

---

## Slide 10 — RAG: Grounded Answers

> RAG stands for Retrieval-Augmented Generation. It means we find the right page first and then answer from it.
> The sources are **2 lender policies and 25 car brochures**. They're split into passages and indexed.
> The search is **scoped**. It only looks at the exact policy version used for the decision, or only at that car's brochure.
> Every answer **cites its source**, and the numbers must match the source. If they don't, the advisor says "I don't know."
> It works **without Gemini** too, using template explanations and extractive brochure answers.
> And again, an explanation can **never change** the recorded decision.

---

## Slide 11 — Demo: Eligibility & Loan Amount

> Let me show it live.
> *(Open Streamlit.)* I'll enter a good applicant: income ₹85,000, score 745.
> Here's **APPROVED**, with the list of rules that passed and the ML score above 0.83.
> In the Loan Amount tab you can see the **₹8 lakh offer, EMI, rate, and fee**, with each calculation step and its clause.

---

## Slide 12 — Demo: Cars & Brochure Q&A

> *(Go to the Cars tab.)* Based on that loan, here's the **shortlist of affordable cars**, each with its EMI and upfront cash.
> *(Pick one car and ask a question, e.g. "What is the mileage?")* The answer comes **from that car's brochure**, with the source shown.
> *(Ask something not in the brochure.)* Here it says **"I don't know"** instead of guessing.

---

## Slide 13 — Demo: Rejection & Explanation

> *(Enter credit score 580.)* Now it's **REJECTED**, and it shows exactly why: **580 against the required 650, clause NW-2.1**.
> *(Click "Explain this decision".)* The explanation is in plain English and quotes the actual policy text.
> *(Optional: show the Next.js dashboard.)* On the lender side, the officer sees this same case with a full audit trail.

---

## Slide 14 — Trust, Security & Audit

> A lending system has to be trustworthy, so here's how I handled that.
> It's **multi-tenant**. There are two lenders, Northwind and Southbay, and each one sees only its own cases, enforced by Row-Level Security in the database.
> There's **role-based access** with four roles: Applicant, Loan Officer, Policy Admin, and Tenant Admin. Login goes through OIDC SSO.
> **Policies are versioned.** A draft does nothing until it's published, and once published it can't be changed.
> **Every decision can be replayed.** We store the inputs, policy version, model score, and hash fingerprints, so we can re-run a decision and prove we get the same result.
> There's a full **audit log**, plus **100+ automated tests** and CI with container image scanning.

---

## Slide 15 — Limitations & Next Steps

> To be upfront about the limitations:
> The data is **synthetic only**. The 5-to-1 cost ratio is an **assumption**. Income is **self-declared** and not verified. And I measured about **48 decisions per second** on a single SQLite process, but I haven't load-tested at production scale.
> For next steps, I'd **retrain on real lender data**, add **bias testing and drift monitoring**, integrate a **credit bureau and document verification**, **load-test PostgreSQL on Kubernetes**, and add an **officer override workflow**.

---

## Slide 16 — Thank You

> To sum up in one line: **the policy engine decides, ML makes it stricter, and RAG explains it.**
> Thank you. I'm happy to take your questions.
