// validate-ca-certificate checks that a file contains exactly one DER X.509 certificate.
package main

import (
	"crypto/x509"
	"fmt"
	"os"
)

func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "usage: validate-ca-certificate DER_FILE")
		os.Exit(2)
	}

	der, err := os.ReadFile(os.Args[1])
	if err == nil {
		_, err = x509.ParseCertificate(der)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
