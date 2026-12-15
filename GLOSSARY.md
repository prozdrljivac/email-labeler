# Email Labeler

Email Labeler is a single-user, self-hosted service for automatically organizing one Gmail mailbox according to user-defined rules.

## Language

**Monitored Mailbox**:
The single Gmail mailbox whose incoming email is organized by Email Labeler.
_Avoid_: User account, inbox

**Rule**:
A user-defined statement pairing Conditions with Actions. An email matches a Rule only when all of that Rule's Conditions match; matching any Rule is sufficient to request its Actions.
_Avoid_: Filter, automation

**Condition**:
A criterion that compares part of an email using an explicit Match Operator. A Rule must contain at least one Condition.
_Avoid_: Matcher, predicate

**Match Operator**:
The comparison a Condition applies, such as contains, equals, or domain.
_Avoid_: Matching mode, implicit match

**Action**:
An operation requested by a Rule for matching email, such as applying a label or archiving it.
_Avoid_: Command, task

**Mailbox Notification**:
A signal that the Monitored Mailbox changed at a particular Gmail History Position. It identifies a range of mailbox changes, not one specific email.
_Avoid_: Email event, message

**History Position**:
The durable point through which mailbox changes have completed successfully. Later Mailbox Notifications are evaluated relative to this point.
_Avoid_: Last message ID, notification ID

**Webhook**:
The authenticated HTTP entry point through which Email Labeler receives Mailbox Notifications.
_Avoid_: Labler, callback
