---
title: Account and settings
description: Profile, display name, password change, and session basics.
category: Getting started
order: 3
---

## Your account

Staff accounts are created by your administrator — there is no public signup for instructor or TA access. Students self-register for course access through course invite codes (see [Courses, roles, and joining](courses-and-roles.md)).

## Settings

The **Settings** page lets staff update their display name (first/last name); learner accounts do not currently have a profile-name editor. Your email address is your login identity and can't be changed there.

Everyone can change their password from Settings: enter your current password, then type the new one twice. Changing your password signs out your other sessions; this session stays signed in.

If you cannot log in, use **Forgot your password?** on the login page and enter your account email. CornMark always shows the same response whether or not that address has an account, so the form cannot be used to discover registered emails. When an account exists, the email contains a single-use reset link that expires after one hour by default. Repeated requests are limited to prevent email flooding, so wait a few minutes before requesting another link. Resetting the password signs out existing sessions.

The **Email notifications** section chooses which events email you. Event notifications — work opening, grades, regrade outcomes, access decisions, submission receipts — are on by default and can each be turned off. Learners can additionally opt in to **deadline reminders** (one email when unsubmitted open work is due within 24 hours, using your own effective deadline) and a **deadline digest** (a daily or Monday weekly summary of unsubmitted work due in the next 7 days across your active courses). Both are off by default, name the course and item with a link, and never contain grades.

Staff also use Settings to add and manage LMS connections — Canvas, D2L Brightspace, Moodle, or the offline fake provider. Canvas and Moodle take an API token plus the instance base URL; D2L Brightspace signs in through its OAuth consent screen. Connections also cover course syncs, reconnects, and deletion. Credentials are stored encrypted and are never shown again. Learners do not manage LMS connections.

![Account settings page](images/account-settings.png)

## Sessions

CornMark uses secure server-side sessions with CSRF protection — you stay signed in until you log out or the session expires. If your session expires mid-task, the app returns you to the login page and then back to where you were; unsaved grading work is protected by the app's save/conflict handling.
