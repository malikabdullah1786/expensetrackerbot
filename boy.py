# -*- coding: utf-8 -*-

import os
import logging
import sqlite3
from datetime import datetime, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    filters,
    CallbackQueryHandler,
    ContextTypes
)
from fpdf import FPDF
from fpdf.enums import XPos, YPos
from fpdf.errors import FPDFException
import io

# --- Configuration ---
# IMPORTANT: Replace 'YOUR_BOT_TOKEN_HERE' with your actual bot token.
# It's highly recommended to use an environment variable for the token in production.
# Example: TOKEN = os.getenv('TELEGRAM_BOT_TOKEN')
TOKEN = os.getenv('TELEGRAM_BOT_TOKEN', '7394273524:AAHLsYeaXddjK3M9JMLvgDRYLPRStqgXV9k')

# IMPORTANT: Add your Telegram User ID(s) here to grant admin access.
# You can find your user ID by messaging @userinfobot on Telegram.
ADMIN_USER_IDS = [
    7669009673, # Your Telegram ID: Muhammad Abdullah (@malikabdullah1786)
]

# Set up logging for the bot
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO # Set to logging.DEBUG for even more detailed output during debugging
)
logger = logging.getLogger(__name__)

# SQLite Database Setup
DB_NAME = "expenses.db"

def init_db():
    """
    Initialize SQLite database: creates users and expenses tables if they don't exist.
    This function is called once when the script starts to ensure the database schema is ready.
    """
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    # Create 'users' table to store user registration details (name, contact info).
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            name TEXT,
            phone TEXT,
            cnic TEXT,
            email TEXT
        )
    ''')

    # Create 'expenses' table to store individual expense records.
    # It includes a foreign key to link expenses to specific users.
    # 'amount' is REAL for floating-point numbers.
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            date TEXT, -- Stored as TEXT in 'YYYY-MM-DD HH:MM:SS' format
            amount REAL,
            category TEXT,
            description TEXT,
            FOREIGN KEY (user_id) REFERENCES users (user_id)
        )
    ''')

    conn.commit()
    conn.close()

# Initialize the database when the script starts
init_db()

# --- Helper Function for Admin Check ---
def is_admin(user_id: int) -> bool:
    """
    Checks if the given user_id is present in the predefined ADMIN_USER_IDS list.
    This controls access to administrative commands.
    """
    return user_id in ADMIN_USER_IDS

# --- FPDF Class using ONLY Built-in Fonts ---
class PDF(FPDF):
    """
    Custom PDF class inheriting from FPDF for generating expense reports.
    This class is configured to use only FPDF's built-in fonts (like Helvetica)
    and handles the substitution of the Rupee symbol for compatibility.
    """
    def __init__(self):
        # Default format is A4 Portrait. Change to super().__init__(format='A3') for A3, or orientation='L' for Landscape.
        super().__init__()
        self.set_font('Helvetica', '', 12)
        logger.warning("Using built-in Helvetica font. Rupee symbol (₹) will be substituted with 'Rs.' in the report.")

    def header(self):
        """
        Defines the header content for each page of the PDF report.
        It sets the font to Helvetica Bold and adds a centered title.
        """
        self.set_font('Helvetica', 'B', 14)
        self.cell(0, 10, 'Expense Report', 0, align='C', new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(5) # Add a small line break after the header

    def footer(self):
        """
        Defines the footer content for each page of the PDF report.
        It displays the current page number and total page count.
        """
        self.set_y(-15) # Position 15 units from the bottom of the page.
        self.set_font('Helvetica', 'I', 8) # Use Helvetica Italic for the footer text.
        self.cell(0, 10, f'Page {self.page_no()}/{{nb}}', 0, align='C')

# Dictionary to temporarily store user-specific data during multi-step conversations.
# This dictionary helps manage the state and context of ongoing interactions (e.g.,
# user registration steps, current expense being added, or expense being edited).
user_data = {}

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handles the /start command.
    Checks if the user is already registered in the database.
    If registered, it welcomes them back and displays the main bot options.
    If it's a new user, it initiates the user registration process by asking for their name.
    """
    user = update.effective_user
    user_id = user.id

    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('SELECT name FROM users WHERE user_id = ?', (user_id,))
    user_exists = cursor.fetchone()
    conn.close()

    if user_exists:
        # User is already registered.
        user_name = user_exists[0]
        # Restore user's name to `user_data` for consistency in conversation flow.
        user_data[user_id] = {'step': 'ready', 'name': user_name}
        reply_text = (
            f"Welcome back, {user_name}! What would you like to do?\n\n"
            "Use /addexpense to add a new expense\n"
            "/myexpenses to view/edit your expenses\n"
            "/report to generate an expense report"
        )
        if is_admin(user_id):
            # Add admin commands if the user is an administrator.
            reply_text += "\n\nAdmin commands:\n/admin_users - View all registered users\n/admin_user_report <user_id> - Get report for a specific user"
        await update.message.reply_text(reply_text)
    else:
        # New user: start the registration process.
        await update.message.reply_text(
            f"Hi {user.first_name}! Welcome to Expense Tracker Bot.\n\n"
            "Please provide your full name to begin registration."
        )
        user_data[user_id] = {'step': 'name'} # Set the next expected step for this user.

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handles incoming text messages from the user.
    This function acts as a central dispatcher for multi-step conversations
    (e.g., user registration, expense entry, or editing existing expenses).
    It directs the conversation flow based on the user's current 'step' stored in `user_data`.
    """
    user_id = update.effective_user.id
    message = update.message.text

    # Ensure the user has started the conversation and has a valid step.
    # This prevents unexpected messages from breaking the conversation flow.
    if user_id not in user_data or 'step' not in user_data[user_id]:
        await update.message.reply_text("Please start with /start command.")
        return

    current_step = user_data[user_id].get('step')

    if current_step == 'name':
        user_data[user_id]['name'] = message
        user_data[user_id]['step'] = 'phone'
        await update.message.reply_text("Thanks! Now please provide your phone number.")

    elif current_step == 'phone':
        user_data[user_id]['phone'] = message
        user_data[user_id]['step'] = 'cnic'
        await update.message.reply_text("Great! Now please provide your CNIC number.")

    elif current_step == 'cnic':
        user_data[user_id]['cnic'] = message
        user_data[user_id]['step'] = 'email'
        await update.message.reply_text("Almost done! Please provide your email address.")

    elif current_step == 'email':
        user_data[user_id]['email'] = message
        user_data[user_id]['step'] = 'ready' # Mark registration as complete.

        # Save user details to SQLite database.
        # `INSERT OR REPLACE` ensures that if a user re-registers, their details are updated.
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT OR REPLACE INTO users (user_id, name, phone, cnic, email)
            VALUES (?, ?, ?, ?, ?)
        ''', (user_id, user_data[user_id]['name'], user_data[user_id]['phone'],
              user_data[user_id]['cnic'], user_data[user_id]['email']))
        conn.commit()
        conn.close()

        reply_text = (
            "Registration complete! You can now start tracking expenses.\n\n"
            "Use /addexpense to add a new expense\n"
            "/myexpenses to view/edit your expenses\n"
            "/report to generate a report"
        )
        if is_admin(user_id):
            reply_text += "\n\nAdmin commands:\n/admin_users - View all registered users\n/admin_user_report <user_id> - Get report for a specific user"
        await update.message.reply_text(reply_text)

    elif current_step == 'expense_amount':
        logger.info(f"User {user_id} entered amount: '{message}'")
        try:
            amount = float(message) # Attempt to convert input to float
            logger.info(f"User {user_id} successfully parsed amount: {amount}")
            user_data[user_id]['current_expense'] = {'amount': amount} # Store amount
            user_data[user_id]['step'] = 'expense_category' # Move to next step
            logger.debug(f"User {user_id} state after amount: {user_data[user_id]}")

            categories_list = [ # Renamed variable for clarity
                ["Food", "Transport"],
                ["Utilities", "Shopping"],
                ["Entertainment", "Other"]
            ]
            keyboard = [
                [InlineKeyboardButton(cat, callback_data=f"cat_{cat}")
                 for cat in row] # Iterate through each category in the current row
                for row in categories_list # Iterate through each row of categories
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)

            logger.info(f"User {user_id} preparing to send category keyboard.")
            await update.message.reply_text(
                "Select a category for this expense:",
                reply_markup=reply_markup
            )
            logger.info(f"User {user_id} category keyboard sent successfully.")

        except ValueError as e:
            # This block handles cases where 'message' cannot be converted to a float
            logger.error(f"ValueError when parsing amount for user {user_id}: '{message}' - {e}", exc_info=True)
            await update.message.reply_text("Please enter a valid number for the amount (e.g., 100 or 50.75). Do not include currency symbols, commas, or spaces.")
        except Exception as e:
            # This block catches any other unexpected errors during this specific step
            logger.error(f"Unexpected error after amount parsing for user {user_id}: {e}", exc_info=True)
            await update.message.reply_text("An internal error occurred after processing the amount. Please try again.")

    elif current_step == 'expense_description':
        user_data[user_id]['current_expense']['description'] = message # Store the expense description.

        await save_expense_to_db(user_id) # Save the complete new expense record to the database.
        await update.message.reply_text(
            "Expense added successfully!\n\n"
            "Use /addexpense to add another or /report to generate a report."
        )
        user_data[user_id]['step'] = 'ready' # Reset step after expense added to allow new commands.

    elif current_step == 'other_category_details':
        # This step is for when the user chose 'Other' category and is now specifying the custom category name.
        user_data[user_id]['current_expense']['category'] = message
        user_data[user_id]['step'] = 'expense_description' # Move to the next step: asking for description.
        await update.message.reply_text("Now please enter a description for this expense:")

    elif current_step == 'awaiting_edit_value':
        # This step is reached when a user is providing the new value for an edited expense field.
        await save_edited_expense(update, context)

    else:
        # If the step is 'ready' or unrecognized, prompt the user for available commands.
        await update.message.reply_text(
            "I'm ready! Please use a command:\n"
            "/addexpense - Add a new expense\n"
            "/myexpenses - View/Edit your expenses\n"
            "/report - Generate an expense report"
        )


async def save_expense_to_db(user_id):
    """
    Saves the current expense details from the `user_data` dictionary to the SQLite database.
    This function is called after all necessary expense details (amount, category, description) are collected.
    """
    expense = user_data[user_id]['current_expense']

    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    try:
        cursor.execute('''
            INSERT INTO expenses (user_id, date, amount, category, description)
            VALUES (?, ?, ?, ?, ?)
        ''', (
            user_id,
            datetime.now().strftime('%Y-%m-%d %H:%M:%S'), # Store date with full timestamp for precision.
            expense['amount'], # This should be a float due to previous parsing
            expense['category'],
            expense['description']
        ))
        conn.commit()
        logger.info(f"Expense for user {user_id} saved successfully to DB.")
    except sqlite3.Error as e:
        logger.error(f"Database error saving expense for user {user_id}: {e}", exc_info=True)
        # In a real application, you might want to inform the user about a DB save error here too
    finally:
        conn.close()

async def add_expense(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handles the /addexpense command.
    Initiates the process of adding a new expense.
    It first checks if the user is registered before allowing them to add expenses.
    """
    user_id = update.effective_user.id

    # Ensure user_data entry exists for the user_id
    # This prevents KeyError if user sends /addexpense before /start or after a bot restart
    if user_id not in user_data:
        user_data[user_id] = {'step': 'ready'} # Initialize with a default 'ready' state
        logger.info(f"Initialized user_data for user {user_id} as it was missing.")

    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('SELECT 1 FROM users WHERE user_id = ?', (user_id,))
    user_exists = cursor.fetchone()
    conn.close()

    if not user_exists:
        await update.message.reply_text("Please complete your registration first using /start.")
        user_data[user_id]['step'] = 'name' # Set step back to name for registration flow
        return

    user_data[user_id]['current_expense'] = {} # Initialize an empty dictionary to store details of the new expense.
    user_data[user_id]['step'] = 'expense_amount' # Set the next expected step to ask for the expense amount.
    await update.message.reply_text("Please enter the amount of the expense:")

async def list_expenses(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handles the /myexpenses command.
    Displays a list of the user's most recent expenses (up to 10) using inline keyboard buttons,
    each offering options to edit or delete that specific expense.
    """
    user_id = update.effective_user.id

    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id, amount, category, description, date
        FROM expenses
        WHERE user_id = ?
        ORDER BY date DESC
        LIMIT 10 -- Limit to the 10 most recent expenses
    ''', (user_id,))
    expenses = cursor.fetchall()
    conn.close()

    if not expenses:
        await update.message.reply_text("You have no expenses yet! Use /addexpense to add one.")
        return

    keyboard = []
    for expense in expenses:
        expense_id, amount, category, description, date = expense
        # Format button text: using 'Rs.' as currency symbol for compatibility with built-in fonts.
        button_text = f"Rs.{amount:.2f} ({category}) - {date[:10]}"
        callback_data = f"exp_{expense_id}" # Callback data to identify the selected expense.
        keyboard.append([InlineKeyboardButton(button_text, callback_data=callback_data)])

    keyboard.append([InlineKeyboardButton("Cancel", callback_data="cancel")]) # Option to cancel the operation.

    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text(
        "Select an expense to edit/delete:",
        reply_markup=reply_markup
    )
    user_data[user_id]['step'] = 'awaiting_expense_selection' # Set step for next interaction.

async def handle_expense_selection(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handles the user's selection of a specific expense from the list presented by `/myexpenses`.
    It then presents further inline keyboard options to either edit or delete the selected expense.
    """
    query = update.callback_query
    await query.answer() # Acknowledge the callback query to remove the loading spinner in Telegram.
    user_id = query.from_user.id

    if query.data == "cancel":
        await query.edit_message_text("Operation cancelled.")
        user_data[user_id]['step'] = 'ready'
        return

    expense_id = int(query.data.split("_")[1]) # Extract the expense ID from the callback data.
    user_data[user_id]['selected_expense_id'] = expense_id # Store the selected expense ID for subsequent actions.

    keyboard = [
        [InlineKeyboardButton("✏️ Edit", callback_data=f"edit_{expense_id}")],
        [InlineKeyboardButton("🗑️ Delete", callback_data=f"delete_{expense_id}")],
        [InlineKeyboardButton("Cancel", callback_data="cancel")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(
        "What would you like to do with this expense?",
        reply_markup=reply_markup
    )
    user_data[user_id]['step'] = 'awaiting_action' # Set step to await the user's choice (edit or delete).

async def delete_expense(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Deletes the selected expense record from the database.
    This function is called when the user confirms deletion via an inline button.
    It includes a security check to ensure only the owner can delete their expense.
    """
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    expense_id = int(query.data.split("_")[1]) # Extract the expense ID from the callback data.

    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    # Delete the expense record, ensuring it belongs to the current user for security.
    cursor.execute('DELETE FROM expenses WHERE id = ? AND user_id = ?', (expense_id, user_id))
    conn.commit()
    conn.close()

    await query.edit_message_text("✅ Expense deleted successfully!")
    user_data[user_id]['step'] = 'ready' # Reset step after operation is complete.

async def edit_expense_options(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handles the 'Edit' button click for a selected expense.
    It presents inline keyboard options to the user, allowing them to choose which specific field
    (Amount, Category, or Description) of the expense they wish to modify.
    """
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    expense_id = int(query.data.split("_")[1]) # Extract the expense ID.
    user_data[user_id]['editing_expense_id'] = expense_id # Store the ID of the expense currently being edited.

    keyboard = [
        [InlineKeyboardButton("Amount", callback_data=f"edit_amount_{expense_id}")],
        [InlineKeyboardButton("Category", callback_data=f"edit_category_{expense_id}")],
        [InlineKeyboardButton("Description", callback_data=f"edit_desc_{expense_id}")],
        [InlineKeyboardButton("Cancel", callback_data="cancel")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(
        "What would you like to edit?",
        reply_markup=reply_markup
    )
    user_data[user_id]['step'] = 'awaiting_edit_choice' # Set step to await the user's choice of field to edit.

async def handle_edit_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handles the user's choice of which expense field to edit (e.g., 'edit_amount', 'edit_category').
    It then prompts the user to enter the new value for that specific field.
    If editing 'category', it presents the predefined category buttons again for selection.
    """
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id

    if query.data == "cancel":
        await query.edit_message_text("Operation cancelled.")
        user_data[user_id]['step'] = 'ready'
        return

    _, field, expense_id = query.data.split("_") # Parse callback data to get the field name and expense ID.
    user_data[user_id]['editing_field'] = field # Store the name of the field currently being edited.
    user_data[user_id]['step'] = 'awaiting_edit_value' # Set the next expected step to receive the new value.

    # If the user chose to edit the 'category', present the category selection buttons again.
    if field == "category":
        categories_list = [
            ["Food", "Transport"],
            ["Utilities", "Shopping"],
            ["Entertainment", "Other"]
        ]
        keyboard = [
            [InlineKeyboardButton(cat, callback_data=f"cat_edit_{expense_id}_{cat}")
             for cat in row] # Callback data includes expense_id for direct update.
            for row in categories_list
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text(
            "Select the new category:",
            reply_markup=reply_markup
        )
    else:
        # For 'amount' or 'description', simply ask the user to type the new value.
        await query.edit_message_text(f"Please enter the new {field}:")

async def save_edited_expense(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Saves the new value for an edited expense field to the database.
    This function is called by `handle_message` when `current_step` is 'awaiting_edit_value'.
    It includes important validation for the field name to prevent SQL injection vulnerabilities
    and robust error handling for database operations.
    """
    user_id = update.effective_user.id
    new_value = update.message.text
    expense_id = user_data[user_id]['editing_expense_id']
    field = user_data[user_id]['editing_field']

    # Define a whitelist of allowed fields that can be updated.
    # This is CRUCIAL for security to prevent malicious SQL injection attempts
    # by ensuring that only valid column names are used in the UPDATE query.
    allowed_fields = ['amount', 'category', 'description']

    # Validate the `field` name against the `allowed_fields` whitelist.
    if field not in allowed_fields:
        logger.warning(f"User {user_id} attempted to edit an invalid field: {field}")
        await update.message.reply_text("Invalid field selected for editing. Operation cancelled.")
        user_data[user_id]['step'] = 'ready' # Reset step if an invalid field is detected.
        return

    # Special handling for the 'amount' field to ensure the new value is a valid number.
    if field == "amount":
        try:
            new_value = float(new_value)
        except ValueError:
            await update.message.reply_text("Please enter a valid number for the amount.")
            return # Exit the function if the amount is not a valid number.

    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    try:
        # Construct the SQL UPDATE query.
        # The column name `{field}` is safely inserted here because it has been
        # strictly validated against the `allowed_fields` whitelist.
        # The `?` placeholders are used for the actual values to prevent SQL injection.
        sql_query = f"UPDATE expenses SET {field} = ? WHERE id = ? AND user_id = ?"

        cursor.execute(sql_query, (new_value, expense_id, user_id))
        conn.commit()
        await update.message.reply_text("✅ Expense updated successfully!")
    except sqlite3.OperationalError as e:
        # Catch SQLite-specific operational errors (e.g., database locked, syntax issues).
        logger.error(f"SQLite Operational Error updating expense {expense_id}, field {field}: {e}", exc_info=True)
        await update.message.reply_text("Database error during update. Please try again or contact support.")
    except Exception as e:
        # Catch any other unexpected errors that might occur during the database operation.
        logger.error(f"Unexpected error updating expense {expense_id}, field {field}: {e}", exc_info=True)
        await update.message.reply_text("An unexpected error occurred during update. Please try again.")
    finally:
        # Ensure the database connection is always closed and the user's step is reset,
        # regardless of whether the update was successful or an error occurred.
        conn.close()
        user_data[user_id]['step'] = 'ready'


async def save_edited_expense_category(update: Update, context: ContextTypes.DEFAULT_TYPE, new_category: str) -> None:
    """
    Specifically handles saving an edited category for an expense.
    This function is called from `button_handler` when a category button is clicked
    during an expense editing flow (after the user chose to edit the category).
    """
    query = update.callback_query
    user_id = query.from_user.id # Use user_id from the callback_query as this is a button interaction.
    expense_id = user_data[user_id]['editing_expense_id'] # Retrieve the ID of the expense currently being edited.

    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    # Update the 'category' field for the specific expense, ensuring it belongs to the current user.
    cursor.execute(f'''
        UPDATE expenses
        SET category = ?
        WHERE id = ? AND user_id = ?
    ''', (new_category, expense_id, user_id))
    conn.commit()
    conn.close()

    await query.edit_message_text("✅ Category updated successfully!")
    user_data[user_id]['step'] = 'ready' # Reset step after the operation is complete.


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handles all incoming Inline Keyboard Button callbacks.
    This function acts as a central dispatcher, routing the interaction to the
    appropriate function based on the `callback_data` associated with the pressed button.
    """
    query = update.callback_query
    await query.answer() # Always answer callback queries to remove the loading spinner in Telegram.

    user_id = query.from_user.id
    data = query.data # The data string associated with the pressed button.

    # Handle admin-specific report callbacks
    if data.startswith('admin_report_'):
        logger.info(f"Admin {user_id} clicked admin_report_ button with data: {data}")
        # Ensure the admin previously initiated an admin report request and target_user_id is stored
        if user_id not in user_data or 'admin_target_user_id' not in user_data[user_id]:
            logger.warning(f"Admin {user_id} tried to get admin report but admin_target_user_id was missing. user_data[{user_id}] current state: {user_data.get(user_id)}")
            await query.edit_message_text("Error: Target user for report not found. Please re-run /admin_user_report.")
            user_data[user_id]['step'] = 'ready' # Reset admin's step
            return

        target_user_id = user_data[user_id]['admin_target_user_id']
        period = data[len('admin_report_'):] # Extract period (e.g., 'daily', 'weekly')

        logger.info(f"Admin {user_id} generating {period} report for target user ID: {target_user_id}")
        await query.edit_message_text(f"Generating {period} report for user ID: {target_user_id}...")
        # Pass the target_user_id to generate_report
        await generate_report(update, context, target_user_id, period)

        # Clean up admin_target_user_id after report generation
        if user_id in user_data and 'admin_target_user_id' in user_data[user_id]:
            del user_data[user_id]['admin_target_user_id']
            logger.debug(f"Cleaned up admin_target_user_id for admin {user_id}.")
        user_data[user_id]['step'] = 'ready' # Reset admin's step
        return

    elif data == "cancel_admin_report":
        logger.info(f"Admin {user_id} cancelled admin report generation.")
        await query.edit_message_text("Admin report operation cancelled.")
        if user_id in user_data and 'admin_target_user_id' in user_data[user_id]:
            del user_data[user_id]['admin_target_user_id']
        user_data[user_id]['step'] = 'ready'
        return

    # Handle regular user category selection
    elif data.startswith('cat_'):
        parts = data.split('_')
        category = parts[-1]

        if len(parts) == 4 and parts[1] == 'edit':
            expense_id = int(parts[2])
            user_data[user_id]['editing_expense_id'] = expense_id
            user_data[user_id]['editing_field'] = 'category'
            await save_edited_expense_category(update, context, category)
            return

        user_data[user_id]['current_expense']['category'] = category

        if category == 'Other':
            user_data[user_id]['step'] = 'other_category_details' # Ask for custom category name.
            await query.edit_message_text(text="You selected 'Other'. Please specify the category name:")
        else:
            user_data[user_id]['step'] = 'expense_description' # Move to asking for description.
            await query.edit_message_text(text=f"Category selected: {category}\n\nNow please enter a description for this expense:")

    # Handle regular user report selection
    elif data.startswith('report_'):
        period = data[7:]
        logger.info(f"User {user_id} generating {period} report for themselves.")
        # For regular users, user_id is the one who clicked the button
        await generate_report(update, context, user_id, period)

    elif data == "cancel": # Handle general 'cancel' button.
        await query.edit_message_text("Operation cancelled.")
        user_data[user_id]['step'] = 'ready'

    elif data.startswith('exp_'): # User selected a specific expense from the list.
        await handle_expense_selection(update, context)

    elif data.startswith('delete_'): # User clicked 'Delete' for an expense.
        await delete_expense(update, context)

    elif data.startswith('edit_') and any(x in data for x in ['amount', 'category', 'desc']):
        # User clicked a specific field to edit (e.g., 'edit_amount_123').
        await handle_edit_choice(update, context)

    elif data.startswith('edit_'): # User clicked the generic 'Edit' button after selecting an expense.
        await edit_expense_options(update, context)

# NEW ADMIN COMMAND HANDLER
async def admin_user_report(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Admin command to generate an expense report for a specific user by their user ID.
    Usage: /admin_user_report <user_id>
    """
    admin_user_id = update.effective_user.id

    if not is_admin(admin_user_id):
        await update.message.reply_text("⛔ You are not authorized to use this command.")
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Usage: `/admin_user_report <user_id>`\nPlease provide a valid numeric user ID.", parse_mode='Markdown')
        return

    target_user_id = int(context.args[0])
    logger.info(f"Admin {admin_user_id} requested report for target user ID: {target_user_id}")

    # Check if the target user actually exists in the database
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('SELECT name FROM users WHERE user_id = ?', (target_user_id,))
    target_user_name_row = cursor.fetchone()
    conn.close()

    if not target_user_name_row:
        logger.warning(f"Admin {admin_user_id} requested report for non-existent user ID: {target_user_id}")
        await update.message.reply_text(f"No user found with ID: `{target_user_id}`.", parse_mode='Markdown')
        return

    target_user_name = target_user_name_row[0]

    # Store the target user ID in the admin's user_data for the next step (period selection)
    if admin_user_id not in user_data:
        user_data[admin_user_id] = {}
        logger.debug(f"Initialized user_data for admin {admin_user_id} as it was missing.")

    user_data[admin_user_id]['admin_target_user_id'] = target_user_id
    user_data[admin_user_id]['step'] = 'awaiting_admin_report_period' # A specific step for admin report flow
    logger.info(f"Stored target_user_id ({target_user_id}) for admin {admin_user_id} in user_data. Current state: {user_data.get(admin_user_id)}")

    # Prepare inline keyboard for report period selection
    keyboard = [
        [
            InlineKeyboardButton("Daily", callback_data=f"admin_report_daily"),
            InlineKeyboardButton("Weekly", callback_data=f"admin_report_weekly"),
        ],
        [
            InlineKeyboardButton("Monthly", callback_data=f"admin_report_monthly"),
            InlineKeyboardButton("Yearly", callback_data=f"admin_report_yearly"),
        ],
        [
            InlineKeyboardButton("Cancel", callback_data="cancel_admin_report") # Specific cancel for admin flow
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text(
        f"Select the report period for user *{target_user_name}* (ID: `{target_user_id}`):",
        reply_markup=reply_markup,
        parse_mode='Markdown'
    )


async def report_options(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handles the /report command for regular users.
    """
    user_id = update.effective_user.id

    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('SELECT 1 FROM users WHERE user_id = ?', (user_id,))
    user_exists = cursor.fetchone()
    conn.close()

    if not user_exists:
        await update.message.reply_text("Please complete your registration first using /start.")
        return

    keyboard = [
        [
            InlineKeyboardButton("Daily", callback_data="report_daily"),
            InlineKeyboardButton("Weekly", callback_data="report_weekly"),
        ],
        [
            InlineKeyboardButton("Monthly", callback_data="report_monthly"),
            InlineKeyboardButton("Yearly", callback_data="report_yearly"),
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text(
        "Select the period for your expense report:",
        reply_markup=reply_markup
    )

async def generate_report(update: Update, context: ContextTypes.DEFAULT_TYPE, report_user_id: int, period: str) -> None:
    """
    Generates a PDF expense report for the specified user and period.
    `report_user_id` is the ID of the user whose report is being generated (can be current user or a target user for admin).
    """
    logger.info(f"generate_report function called for report_user_id: {report_user_id} and period: {period}. Initiated by: {update.effective_user.id}")

    try:
        now = datetime.now()

        start_date_obj = None
        end_date_obj = None

        if period == 'daily':
            start_date_obj = now.replace(hour=0, minute=0, second=0, microsecond=0)
            end_date_obj = now.replace(hour=23, minute=59, second=59, microsecond=999999)
        elif period == 'weekly':
            start_date_obj = now - timedelta(days=now.weekday())
            start_date_obj = start_date_obj.replace(hour=0, minute=0, second=0, microsecond=0)
            end_of_week = start_date_obj + timedelta(days=6, hours=23, minutes=59, seconds=59, microseconds=999999)
            end_date_obj = min(end_of_week, now.replace(hour=23, minute=59, second=59, microsecond=999999))
        elif period == 'monthly':
            start_date_obj = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            if now.month == 12:
                last_day_of_month = now.replace(year=now.year + 1, month=1, day=1) - timedelta(days=1)
            else:
                last_day_of_month = now.replace(month=now.month + 1, day=1) - timedelta(days=1)

            end_of_month = last_day_of_month.replace(hour=23, minute=59, second=59, microseconds=999999)
            end_date_obj = min(end_of_month, now.replace(hour=23, minute=59, second=59, microsecond=999999))
        elif period == 'yearly':
            start_date_obj = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
            end_of_year = now.replace(month=12, day=31, hour=23, minute=59, second=59, microsecond=999999)
            end_date_obj = min(end_of_year, now.replace(hour=23, minute=59, second=59, microsecond=999999))

        if start_date_obj is None: # Fallback if period is unrecognized
            start_date_obj = now.replace(hour=0, minute=0, second=0, microsecond=0)
            end_date_obj = now.replace(hour=23, minute=59, second=59, microsecond=999999)

        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()

        start_date_str = start_date_obj.strftime('%Y-%m-%d %H:%M:%S')
        end_date_str = end_date_obj.strftime('%Y-%m-%d %H:%M:%S')

        logger.info(f"Querying DB for expenses of user {report_user_id} from {start_date_str} to {end_date_str}")
        cursor.execute('''
            SELECT date, amount, category, description
            FROM expenses
            WHERE user_id = ? AND date BETWEEN ? AND ?
            ORDER BY date
        ''', (report_user_id, start_date_str, end_date_str)) # Use report_user_id here
        expenses = cursor.fetchall()

        logger.info(f"Querying DB for user details of user {report_user_id}")
        cursor.execute('SELECT name, phone, cnic, email FROM users WHERE user_id = ?', (report_user_id,)) # Use report_user_id here
        user_details_row = cursor.fetchone()
        conn.close()

        if not expenses:
            logger.info(f"No expenses found for user ID {report_user_id} for period {period}.")
            await context.bot.send_message(
                chat_id=update.effective_user.id, # Send message to the user who requested the report (admin or regular user)
                text=f"No expenses found for user ID `{report_user_id}` for the {period} period.", # Clarify which user
                parse_mode='Markdown'
            )
            return
        else:
            logger.info(f"Found {len(expenses)} expenses for user ID {report_user_id}. Proceeding with PDF generation.")

        pdf = PDF()
        pdf.add_page()
        pdf.alias_nb_pages()

        pdf.set_y(30)

        user_name, user_phone, user_cnic, user_email = "Unknown User", None, None, None
        if user_details_row:
            user_name, user_phone, user_cnic, user_email = user_details_row

        pdf.set_font('Helvetica', '', 10)
        pdf.cell(0, 7, f"Report for: {user_name} (ID: {report_user_id})", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        if user_phone:
            pdf.cell(0, 7, f"Phone: {user_phone}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        if user_cnic:
            pdf.cell(0, 7, f"CNIC: {user_cnic}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        if user_email:
            pdf.cell(0, 7, f"Email: {user_email}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

        pdf.ln(5)

        pdf.cell(0, 7, f"Period: {start_date_obj.strftime('%Y-%m-%d %H:%M:%S')} to {end_date_obj.strftime('%Y-%m-%d %H:%M:%S')}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(10)

        pdf.set_font('Helvetica', 'B', 10)
        pdf.set_fill_color(200, 220, 255)

        page_width = pdf.w - pdf.l_margin - pdf.r_margin

        # Define adjusted column widths using precise percentages
        col_width_date_perc = 0.18
        col_width_category_perc = 0.20
        col_width_amount_perc = 0.18 # Increased Amount width for better fit, adjusted from 0.16
        # Remaining width for Description ensures all percentages sum to exactly 1.0
        col_width_description_perc = 1.0 - (col_width_date_perc + col_width_category_perc + col_width_amount_perc)

        col_width_date = page_width * col_width_date_perc
        col_width_category = page_width * col_width_category_perc
        col_width_description = page_width * col_width_description_perc
        col_width_amount = page_width * col_width_amount_perc

        logger.debug(f"Calculated column widths: Date={col_width_date:.2f}, Category={col_width_category:.2f}, Description={col_width_description:.2f}, Amount={col_width_amount:.2f}")

        # Column Headers - New Order
        pdf.cell(col_width_date, 7, "Date", 1, align='C', fill=1, new_x=XPos.RIGHT)
        pdf.cell(col_width_category, 7, "Category", 1, align='C', fill=1, new_x=XPos.RIGHT)
        pdf.cell(col_width_description, 7, "Description", 1, align='C', fill=1, new_x=XPos.RIGHT)
        pdf.cell(col_width_amount, 7, "Amount", 1, align='C', fill=1, new_x=XPos.LMARGIN, new_y=YPos.NEXT) # Last column, move to next line

        pdf.set_font('Helvetica', '', 9)

        total = 0
        line_height = 5

        for expense in expenses:
            date_str, amount, category, description = expense

            try:
                expense_date_dt = datetime.strptime(date_str, '%Y-%m-%d %H:%M:%S')
                formatted_date = expense_date_dt.strftime('%Y-%m-%d')
            except ValueError:
                formatted_date = date_str.split(' ')[0]

            desc_text = description if description else ""

            num_lines = pdf.get_string_width(desc_text) / col_width_description
            required_height_desc = max(line_height, (int(num_lines) + 1) * line_height)

            # Check for page break BEFORE printing the row
            if pdf.get_y() + required_height_desc + pdf.b_margin > pdf.h:
                pdf.add_page()
                pdf.set_font('Helvetica', 'B', 10)
                pdf.set_fill_color(200, 220, 255)
                # Reprint headers on new page - New Order
                pdf.cell(col_width_date, 7, "Date", 1, align='C', fill=1, new_x=XPos.RIGHT)
                pdf.cell(col_width_category, 7, "Category", 1, align='C', fill=1, new_x=XPos.RIGHT)
                pdf.cell(col_width_description, 7, "Description", 1, align='C', fill=1, new_x=XPos.RIGHT)
                pdf.cell(col_width_amount, 7, "Amount", 1, align='C', fill=1, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                pdf.set_font('Helvetica', '', 9)

            start_y = pdf.get_y()

            # Print cells in new order
            pdf.cell(col_width_date, required_height_desc, formatted_date, 1, align='L', new_x=XPos.RIGHT)
            pdf.cell(col_width_category, required_height_desc, category, 1, align='L', new_x=XPos.RIGHT)

            # For multi_cell (Description), need to save position and then restore for next single cell
            pdf.set_xy(pdf.get_x(), start_y) # Set X to start of Description column, Y to start of row
            pdf.multi_cell(col_width_description, line_height, desc_text, 1, 'L')

            # After multi_cell, current X is at the end of the multicell, and Y is below it.
            # We need to jump X to the start of the Amount column, and Y back to the start of the row.
            pdf.set_xy(pdf.l_margin + col_width_date + col_width_category + col_width_description, start_y)
            pdf.cell(col_width_amount, required_height_desc, str(amount), 1, align='R', new_x=XPos.LMARGIN, new_y=YPos.NEXT) # Amount is last

            # Reset Y for the start of the next row. Y will be `start_y + required_height_desc`.
            pdf.set_xy(pdf.l_margin, start_y + required_height_desc)

            total += amount

        pdf.set_font('Helvetica', 'B', 11)
        pdf.set_fill_color(200, 220, 255)

        # Total line - new position and alignment
        # "Total:" text spans Date, Category, Description columns, LEFT-ALIGNED
        # The width for "Total:" is the sum of Date, Category, and Description columns
        pdf.cell(col_width_date + col_width_category + col_width_description, 10, "Total:", 1, align='L', fill=1, new_x=XPos.RIGHT)
        # Total amount is under the Amount column, RIGHT-ALIGNED
        pdf.cell(col_width_amount, 10, f"Rs.{total:.2f}", 1, align='R', fill=1, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

        pdf_bytes = io.BytesIO(pdf.output(dest='S'))
        pdf_bytes.seek(0)

        # Send the document to the user who initiated the report generation (admin or regular user)
        await context.bot.send_document(
            chat_id=update.effective_user.id,
            document=pdf_bytes,
            filename=f"expense_report_user_{report_user_id}_{period}_{now.strftime('%Y%m%d_%H%M%S')}.pdf",
            caption=f"Here's the {period} expense report for user ID `{report_user_id}`"
        )

    except FPDFException as e:
        logger.error(f"FPDF Error generating report for user {report_user_id}: {e}", exc_info=True)
        await context.bot.send_message(
            chat_id=update.effective_user.id,
            text="Sorry, there was an error generating your report due to a PDF formatting issue. This sometimes happens with unexpected characters."
        )
    except Exception as e:
        logger.error(f"General Error generating report for user {report_user_id}: {e}", exc_info=True)
        await context.bot.send_message(
            chat_id=update.effective_user.id,
            text="Sorry, an unexpected error occurred while generating your report. Please try again later."
        )

async def admin_users(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id

    if not is_admin(user_id):
        await update.message.reply_text("⛔ You are not authorized to use this command.")
        return

    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('SELECT user_id, name, phone, cnic, email FROM users')
    all_users = cursor.fetchall()
    conn.close()

    if not all_users:
        await update.message.reply_text("No users are registered yet.")
        return

    response_messages = ["*Registered Users:*\n"]
    for user_row in all_users:
        u_id, name, phone, cnic, email = user_row
        user_info = (
            f"User ID: `{u_id}`\n"
            f"Name: *{name}*\n"
            f"Phone: `{phone if phone else 'N/A'}`\n"
            f"CNIC: `{cnic if cnic else 'N/A'}`\n"
            f"Email: `{email if email else 'N/A'}`\n"
            "-----------------------------\n"
        )
        response_messages.append(user_info)

    full_message = "\n".join(response_messages)
    message_chunks = [full_message[i:i + 4000] for i in range(0, len(full_message), 4000)]

    for chunk in message_chunks:
        await update.message.reply_text(chunk, parse_mode='Markdown')

async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error(msg="Exception while handling an update:", exc_info=context.error)

    try:
        if update.callback_query:
            await update.callback_query.message.reply_text("An error occurred. Please try again.")
        elif update.message:
            await update.message.reply_text("An error occurred. Please try again.")
    except Exception as e:
        logger.error(f"Error in error handler while attempting to send message: {e}")

def main() -> None:
    application = ApplicationBuilder().token(TOKEN).build()

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("addexpense", add_expense))
    application.add_handler(CommandHandler("report", report_options))
    application.add_handler(CommandHandler("myexpenses", list_expenses))
    application.add_handler(CommandHandler("admin_users", admin_users))
    application.add_handler(CommandHandler("admin_user_report", admin_user_report))

    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    application.add_handler(CallbackQueryHandler(button_handler))

    application.add_error_handler(error_handler)

    logger.info("Bot is starting...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == '__main__':
    if any(not isinstance(uid, int) for uid in ADMIN_USER_IDS) or len(ADMIN_USER_IDS) == 0:
        logger.warning("WARNING: Please ensure ADMIN_USER_IDS contains valid integer Telegram User IDs.")

    main()