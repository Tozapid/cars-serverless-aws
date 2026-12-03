variable "name" {
  type        = string
  description = "Prefix of every resource name, such as cars; bucket names add the account id."
}

variable "demo" {
  type        = bool
  default     = false
  description = "Public demo: the sign-in screen shows and fills in the demo sign-in, the settings hide the password and two-factor authentication, and administrators may look at the users but not change them."
}

variable "domain_name" {
  type        = string
  default     = ""
  description = "Name of the page, such as cars.example.com, in the Route 53 zone route53_zone_name. Empty: the page answers at its CloudFront address (the demo)."
}

variable "route53_zone_name" {
  type        = string
  default     = ""
  description = "Public Route 53 zone of domain_name; the stack writes the certificate's validation, the alias records and, with sender_address, the records of the SES identity there."
}

variable "admin_email" {
  type        = string
  description = "Sign-in of the first user, an administrator. Self sign-up is off; administrators invite the others on the page."
}

variable "admin_password" {
  type        = string
  default     = ""
  sensitive   = true
  description = "Permanent password of the first user; the demo publishes it and the reset puts it back. Empty: Cognito mails admin_email a temporary password instead."
}

variable "reset_delay_hours" {
  type        = number
  default     = 0
  description = "Hours after the first change through the API that the demo goes back to its initial state: the table and the files are wiped, the examples of seed/seed.json written again, the first user gets admin_password back and other users go. 0, the default, turns the reset off. Nothing runs on a schedule: a demo nobody changes is not reset."

  validation {
    condition     = var.reset_delay_hours >= 0
    error_message = "reset_delay_hours is a number of hours, 0 for no reset."
  }
}

variable "file_max_bytes" {
  type        = number
  default     = 10485760
  description = "Maximum size of one attached file (a receipt, a photo, a PDF). The page shrinks a photo to 2000 pixels before the upload."
}

variable "sender_address" {
  type        = string
  default     = ""
  description = "From address of the reminders, such as alert@cars.example.com, on domain_name, which the module makes an SES identity (ses.tf) unless ses_identity is false. Empty, or the demo: no mails."

  validation {
    condition     = var.sender_address == "" || can(regex("^[^@\\s]+@[^@\\s]+$", var.sender_address))
    error_message = "sender_address is an email address or empty."
  }
}

variable "reminder_schedule" {
  type        = string
  default     = "cron(0 6 * * ? *)"
  description = "When the daily job looks for reminders that are due (EventBridge, UTC) and mails them."
}

variable "reminder_lead_days" {
  type        = number
  default     = 14
  description = "A reminder is due this many days before its date. The page marks it and the daily job mails it."

  validation {
    condition     = var.reminder_lead_days >= 0
    error_message = "reminder_lead_days is not negative."
  }
}

variable "reminder_lead_km" {
  type        = number
  default     = 1000
  description = "A reminder is due this many kilometres before its distance."

  validation {
    condition     = var.reminder_lead_km >= 0
    error_message = "reminder_lead_km is not negative."
  }
}

variable "releases_repository" {
  type        = string
  default     = "Tozapid/terraform-aws-cars-serverless"
  description = "GitHub repository (owner/name) whose releases the settings compare the version of the site with. Empty turns the check off."
}

variable "access_logs_bucket" {
  type        = string
  default     = ""
  description = "Bucket that the access logs of this site go to, such as the logs_bucket of an overview of the account (Tozapid/terraform-aws-account-serverless): the standard logs (v2) of the distribution under cloudfront/<name>/, and the S3 server access logs of the files bucket under s3/. Its policy has to let delivery.logs.amazonaws.com and logging.s3.amazonaws.com write there. Empty: no access logs."
}

variable "files_key_from" {
  type        = string
  default     = null
  description = "Name of a deployed stack of this project whose CloudFront key signs the file cookies, instead of a key of its own; \"\" for its own. Unset: a preview (<name>-pr<N>) uses <name>'s, any other stack its own. The account allows ten CloudFront public keys."
}

variable "ses_identity" {
  type        = bool
  default     = true
  description = "Whether the module makes domain_name the SES identity of sender_address, with its DKIM, MAIL FROM and DMARC records (ses.tf). False when the caller manages that identity itself."
}

variable "totp_issuer" {
  type        = string
  default     = "Cars"
  description = "Name of the site in an authenticator app, for two-factor authentication."
}
