from app.models.entity import Entity, EntityType
from app.models.user import User, UserRole, UserActivityDay
from app.models.company import Company
from app.models.company_site import CompanySite
from app.models.contact import Contact
from app.models.status import Status, EntityStatus
from app.models.function import Function
from app.models.contact_company import ContactCompany, ContactCompanyFunction
from app.models.communication import CommunicationChannel
from app.models.address import Address
from app.models.entity_log import EntityLog
from app.models.catalogue import CatalogueItem
from app.models.invoice import Invoice, InvoiceLine
from app.models.payment import Payment, PaymentMethod
from app.models.client_payment import ClientPayment, PaymentAllocation, CreditAllocation, PaymentDocument
from app.models.ticket import Ticket, TicketContact, TicketMessage, TicketAttachment, TicketTimePeriod, TicketTimeAdjustment, TicketLine, TicketExternalRef
from app.models.maintenance import ClientAccess
from app.models.equipment import Equipment
from app.models.telephony import DID, Extension
from app.models.purchase_order import PurchaseOrder, PurchaseOrderLine
from app.models.portal import PortalUser
from app.models.portal_security import PortalLoginCode, BlockedIp, PortalEvent
from app.models.telephony_lock import TelephonyLock
from app.models.telephony_draft import TelephonyDraft  # TASK-063 : brouillon du constructeur
from app.models.ecom import EcomOrder, EcomOrderLine
from app.models.task import Task, TaskReminder
from app.models.installation_photo import InstallationPhoto
from app.models.email_open import EmailOpen
from app.models.devis import Devis, DevisLine
from app.models.appointment import Appointment
from app.models.recurring_billing import CompanyRecurringBilling, RecurringBillingLine
from app.models.backup import CloudBackupConnection, BackupCycle, BackupRunLog
from app.models.cdr_report import CdrReportSchedule, CdrReportRunLog
from app.models.bank_account import BankAccount, BankStatementImport, BankTransaction, BankPayeeRule, InteracNotice, CardReceipt, CardRepaymentAllocation, BankDepositSplit, ClientRefund
from app.models.tax import TaxAdjustment, TaxPayment, TaxObligation, TaxDeclaration, GovCredit
from app.models.purchases import ExpenseLine, ReceiptDocument, BillDocument, VendorMailScan
from app.models.purchases import Vendor, ExpenseCategory, Expense, RecurringExpense, Bill, BillLine, RecurringBill, RecurringBillLine, VendorPayment, VendorPaymentAllocation, VendorCredit, VendorCreditAllocation
from app.models.document_counter import DocumentCounter
from app.models.barter import BarterExchange, BarterDeduction, BarterFile, BarterApplication
from app.models.mailbox import Mailbox, MailBlock, MailFolder, MailMessage, MailRule
from app.models.zeko import ZekoProject, ZekoConversation, ZekoMessage, ZekoInvocation, ZekoRule, ZekoMailScan, ZekoProposal, ZekoDrop
from app.models.sales_rep import SalesRep, CommissionEntry
from app.models.former_info import FormerInfo
from app.models.audio_device import AudioDevice
from app.models.conversation import Conversation, ConversationSegment, VoicePrint, VoiceCheck
from app.models.privilege import PrivilegeProfile
from app.models.assist import AssistGroup, AssistSession, AssistRecording
from app.models.sms import SmsMessage
from app.models.voip import VoipRinging, VoipCallLog  # noqa: F401
from app.models.support_minutes import TicketSupportMinutes  # noqa: F401  (TASK-006.44)
from app.models.mobile import MobileSession, MobilePrivacyConsent, TicketAssignee, KmRateCra, KmBonus, EmployeeExpenseCategory, MobileTrip, MobileTripPoint, EmployeeExpense, EmployeeExpenseLog, CompanyVehicle, VehicleOdometer, MobileSipAccount  # noqa: F401  (TASK-064 app mobile)
