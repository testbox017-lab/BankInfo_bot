package ua.bankinfo.app

import org.junit.Assert.assertEquals
import org.junit.Test
import java.io.IOException
import java.util.concurrent.ExecutionException

class PushReasonTest {
    @Test
    fun showsDeepestCause() {
        val e = IOException("java.util.concurrent.ExecutionException", ExecutionException(IOException("SERVICE_NOT_AVAILABLE")))
        assertEquals("SERVICE_NOT_AVAILABLE", rootCause(e))
        assertEquals("IllegalStateException", rootCause(IllegalStateException()))
    }
}
