use thiserror::Error;

/// Typed errors returned by [`crate::SystemBackend`] implementations.
#[derive(Debug, Error)]
pub enum PlatformError {
    #[error("عملیات روی این سیستم‌عامل یا نشست پشتیبانی نمی‌شود: {0}")]
    Unsupported(String),

    #[error("ابزار یا سرویس سیستمی لازم یافت نشد: {0}")]
    MissingDependency(String),

    #[error("دسترسی رد شد: {0}")]
    PermissionDenied(String),

    #[error("موردی پیدا نشد: {0}")]
    NotFound(String),

    #[error("ورودی نامعتبر: {0}")]
    InvalidInput(String),

    #[error("تایید کاربر برای انجام این عملیات حساس الزامی است: {0}")]
    ConfirmationRequired(String),

    #[error("خطای سیستم‌عامل: {0}")]
    OsError(String),

    #[error("خطای ورودی/خروجی: {0}")]
    Io(#[from] std::io::Error),
}

pub type PlatformResult<T> = Result<T, PlatformError>;
