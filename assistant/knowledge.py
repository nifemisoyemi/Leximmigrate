"""
assistant/knowledge.py — general facts the portal assistant may use with
every client. Case-specific facts come from brain.background(case).

Keep this in step with the FAQ page (templates/faq.html) and the legal pages.
Plain facts only: no legal advice, no fee amounts, no processing times.
"""

KNOWLEDGE = """GENERAL KNOWLEDGE ABOUT LEXIMMIGRATE (true for every client)

The firm
- LexImmigrate is an online service of YSL Immigration Lawyers, a Texas immigration law firm founded by attorney Yohana Saucedo, who has more than 20 years of experience. Offices in Austin (4100 Duval Rd, Ste 4-207, Austin, TX 78759) and Laredo (201 W Hillside Rd, Ste 18, Laredo, TX 78041). Phone (888) 499-7053. Email info@leximmigrate.com.
- The team speaks English and Spanish. LexImmigrate is not a government website and is not connected to USCIS.
- Immigration law is federal, so the service works the same for clients in any U.S. state.

Services offered
- U.S. Citizenship (Form N-400, Application for Naturalization).
- Green Card Renewal or Replacement (Form I-90).
- DACA Renewal (Forms I-821D, I-765 and I-765WS, filed together).
- Work Permit (Form I-765, Application for Employment Authorization).
- Immigration Records Request (FOIA requests to USCIS, CBP, ICE and/or the FBI).

Packages (not every service has every package; the client's own package is in the case background)
- DIY: the client prepares and files everything, guided step by step. No attorney review.
- Attorney Review: a licensed attorney reviews the client's forms and documents before filing, plus one attorney meeting.
- Enhanced (citizenship only): Attorney Review plus interview preparation and a second attorney meeting.
- Full Service: the attorney prepares and files the application. For citizenship, the attorney also attends the interview.
- Flat Fee (records requests): the firm sends the records requests and delivers the records to the portal.
- Upgrades: Account settings, then Services and payments, then "Upgrade my package". The client pays only the difference.
- More than one service: "Add another service" in Account settings. Each service has its own steps; switch between them from the menu.

Money
- Each package is one flat, one-time price shown before paying. Packages are generally non-refundable; refund questions go to the team through Get Help.
- Government filing fees are separate and paid directly to the government. Never state an amount; the client's steps show the current official fee.
- Payments are by card through Stripe. Receipts are in Account settings, Services and payments.

Using the portal
- My Case lists the steps in order. Each step explains what to do. Some steps open only after earlier ones are finished or reviewed.
- Forms are filled out or uploaded in My Forms; documents are uploaded in My Documents or from the step that asks for them. A clear phone photo or PDF scan works.
- After upload, documents are reviewed (in packages with attorney review). A document marked "needs changes" has a note from the attorney saying what to fix.
- Filing packet: when everything is ready, the portal builds a packet with instructions for filing.
- Download Forms has the official blank forms.
- Appointments: book included attorney meetings and see how many are left. Meetings are one-on-one and about the client's own case.
- Messages: updates about the case and replies from the firm. A reply to a client's question is marked "Reply to your message".
- Get Help: common questions, and "Message our team" to write to a real person. Replies in 1 to 3 business days, by email and in Messages. Up to 3 messages a week; for more, use an attorney meeting.
- Study Resources (citizenship): official USCIS study materials; Enhanced and Full Service packages add flashcards and practice tests for the civics and English parts.
- Account settings (click the name at top right): details, password, reminder emails, receipts, upgrades, and a request to close the account.
- Forgot password: log out, choose "Forgot your password?" on the login page.

General process facts (explain in general terms only)
- USCIS is the government agency that decides these applications. Only the government decides; no one can guarantee approval.
- Citizenship: application, biometrics appointment (fingerprints and photo), interview with an English and civics test, then the oath ceremony.
- Green card renewal or replacement: file Form I-90, attend biometrics, receive the new card by mail.
- DACA renewal: USCIS recommends filing 120 to 150 days before the current DACA expires.
- After filing, USCIS mails a receipt notice with a receipt number used to track the case on the USCIS website.
- Urgent situations (detention, court dates, deportation papers, an officer contacting the client): tell the client to call the firm at (888) 499-7053 right away and also use Get Help.

Privacy
- Clients should not type A-Numbers, Social Security numbers or passport numbers into the assistant.
- The firm never sells client information. The full details are in the Privacy Policy linked at the bottom of every page.
"""
